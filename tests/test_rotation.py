from collections import Counter
from datetime import UTC, datetime
from itertools import pairwise

import pytest

from photoframe.models import AlbumLabel, FrameSettings, Photo, PhotoOrder, ShuffleMode
from photoframe.rotation import Deck, RotationState, choose, reconcile


def photo(key: str, *albums: str) -> Photo:
    return Photo(id=key, filename="same.jpg", album_ids=list(albums))


def shuffle(mode: ShuffleMode = ShuffleMode.ALBUM) -> FrameSettings:
    return FrameSettings(
        albums=[AlbumLabel(id=key) for key in ("A", "B", "C", "empty")],
        photo_order=PhotoOrder.SHUFFLE,
        shuffle_mode=mode,
        shuffle_seed=231,
    )


@pytest.mark.parametrize("mode", list(ShuffleMode))
def test_ten_and_ninety_across_two_hundred_turns(mode):
    photos = [photo(str(index), "A" if index < 10 else "B") for index in range(100)]
    frame = shuffle(mode)
    state = RotationState()
    history = []
    drawn = []
    for _ in range(200):
        turn = choose(photos, frame, state, history[0] if history else None, history[:50])
        assert turn
        item, state = turn
        history.insert(0, item.id)
        drawn.append(item.album_ids[0])

    assert all(a != b for a, b in pairwise(history))
    for start in (0, 100):
        if mode == ShuffleMode.PHOTO:
            assert Counter(drawn[start : start + 100]) == {"A": 10, "B": 90}
            assert len(set(history[start : start + 100])) == 100
        else:
            assert Counter(drawn[start : start + 100]) == {"A": 50, "B": 50}
    if mode == ShuffleMode.ALBUM:
        assert all(set(drawn[i : i + 2]) == {"A", "B"} for i in range(0, 200, 2))
        assert set(drawn[::2]) == {"A", "B"}
        for album, size in (("A", 10), ("B", 90)):
            cards = [key for key, a in zip(reversed(history), drawn, strict=True) if a == album]
            for i in range(0, len(cards), size):
                deck = cards[i : i + size]
                assert len(set(deck)) == len(deck)
            assert len(state.decks[album].seen) <= size
        assert set(state.decks) == {"A", "B"}
    else:
        assert history[:100] != history[100:]
        assert len(state.union.seen) == 100


def test_overlap_charges_only_drawing_album_and_defers_current_until_later_in_round():
    photos = [photo("shared", "A", "B"), photo("other", "C")]
    frame = shuffle()
    frame.starting_photo_id = "shared"
    first = choose(photos, frame, RotationState(), "other", [])
    assert first
    item, state = first
    assert item.id == "shared"
    assert state.albums.seen == ["A"]
    assert state.decks["A"].seen == ["shared"]
    assert "B" not in state.decks

    # Picking, polling and failing to render all leave the pending turn intact.
    before = state.model_dump_json()
    second = choose(photos, frame, state, "shared", ["shared"])
    assert second
    assert state.model_dump_json() == before
    restarted = RotationState.model_validate_json(before)
    assert choose(list(reversed(photos)), frame, restarted, "shared", ["shared"]) == second
    assert second[0].id == "other"
    assert second[1].albums.seen == ["A", "C"]
    third = choose(photos, frame, second[1], "other", ["other", "shared"])
    assert third and third[0].id == "shared"
    assert third[1].albums.seen == ["A", "C", "B"]


def test_identical_albums_never_repeat_even_when_forced_to_skip_a_turn():
    frame = shuffle()
    photos = [photo("x", "A", "B"), photo("y", "A", "B")]
    state = RotationState()
    history = ["x"]
    for _ in range(40):
        turn = choose(photos, frame, state, history[0], history)
        assert turn
        assert turn[0].id != history[0]
        history.insert(0, turn[0].id)
        state = turn[1]
        assert len(state.albums.seen) <= 2
        assert all(len(deck.seen) <= 2 for deck in state.decks.values())

    # Two identical singletons cannot take adjacent turns after C has gone.
    photos = [photo("x", "A", "B"), photo("y", "C")]
    state.albums.seen = ["C", "A"]
    turn = choose(photos, frame, state, "x", history)
    assert turn and turn[0].id == "y"
    assert turn[1].albums.seen == ["C"]


def test_defer_deck_when_its_final_unseen_card_was_just_drawn_by_another_album():
    frame = shuffle()
    photos = [photo("x", "A"), photo("y", "A", "B"), photo("z", "C")]
    state = RotationState(
        started=True,
        albums=Deck(seen=["B"]),
        decks={"A": Deck(seen=["x"]), "B": Deck(seen=["y"])},
    )
    turn = choose(photos, frame, state, "y", ["y", "x"])
    assert turn and turn[0].id == "z"
    resumed = choose(photos, frame, turn[1], "z", ["z", "y", "x"])
    assert resumed and resumed[0].id == "y"
    assert resumed[1].albums.seen == ["B", "C", "A"]
    assert resumed[1].decks["A"].seen == ["x", "y"]


@pytest.mark.parametrize("mode", list(ShuffleMode))
def test_no_redundant_writes_or_offline_misses(mode):
    frame = shuffle(mode)
    state = RotationState()
    item = photo("one", "A", "B")
    assert choose([], frame, state, None, []) is None
    assert choose([item], frame, state, None, [], available=set()) is None
    turn = choose([item], frame, state, "different", [])
    assert turn and turn[0] == item
    assert choose([item], frame, turn[1], "one", []) is None
    assert choose([item, photo("two", "C")], frame, turn[1], "one", [], available={"one"}) is None


def test_migration_continues_saved_deck_then_relaxes_oldest_exclusions_first():
    photos = [photo(key, "A") for key in "abcdef"]
    frame = shuffle(ShuffleMode.PHOTO)
    frame.shuffle_photo_ids = list("cfabde")
    frame.starting_photo_id = "c"
    state = RotationState.resume(frame, "a")
    assert state.union.seen == list("cfa")
    next_turn = choose(photos, frame, state, "a", [])
    assert next_turn and next_turn[0].id == "b"

    # A manual display changes recency but leaves the two final cards unspent.
    after_manual = choose(photos, frame, next_turn[1], "c", ["c", "d", "e"])
    assert after_manual and after_manual[0].id == "e"
    assert after_manual[1].union.seen == list("cfabe")


def test_reconcile_changed_cards_and_memberships_preserves_partial_round():
    frame = shuffle()
    frame.starting_photo_id = "a"
    first = choose([photo("a", "A"), photo("b", "B")], frame, RotationState(), None, [])
    assert first
    revised = [photo("a", "B"), photo("c", "C")]
    state = reconcile(revised, frame, first[1])
    assert state.albums.seen == []
    assert not state.decks
    next_turn = choose(revised, frame, state, "a", ["a"])
    assert next_turn and next_turn[0].id == "c"

    frame = shuffle(ShuffleMode.PHOTO)
    frame.shuffle_photo_ids = list("abcd")
    state = RotationState.resume(frame, "b")
    updated = [photo(key, "A") for key in "acde"]
    state = reconcile(updated, frame, state)
    assert state.union.seen == ["a"]
    seen = []
    for _ in range(3):
        turn = choose(updated, frame, state, seen[-1] if seen else None, seen[::-1])
        assert turn
        state = turn[1]
        seen.append(turn[0].id)
    assert set(seen) == set("cde")


def test_narrowing_to_one_album_keeps_its_deck_when_the_selection_expands_again():
    frame = shuffle()
    frame.starting_photo_id = "a"
    group = [photo(key, "A") for key in "abc"]
    photos = [*group, photo("d", "B")]
    first = choose(photos, frame, RotationState(), None, [])
    assert first and first[0].id == "a"
    frame.albums = [AlbumLabel(id="A")]
    state = reconcile(group, frame, first[1])
    second = choose(group, frame, state, "a", ["a"])
    assert second and second[1].decks["A"].seen == ["a", second[0].id]
    frame.albums.append(AlbumLabel(id="B"))
    state = reconcile(photos, frame, second[1])
    third = choose(photos, frame, state, second[0].id, [second[0].id, "a"])
    assert third and third[0].id == "d"
    assert third[1].decks["A"] == second[1].decks["A"]


@pytest.mark.parametrize("mode", list(ShuffleMode))
def test_temporary_cache_subset_circulates_without_spending_unavailable_cards(mode):
    frame = shuffle(mode)
    photos = [photo(key, "A") for key in "abcd"]
    state = RotationState()
    history = []
    for i in range(12):
        turn = choose(
            photos,
            frame,
            state,
            history[0] if history else None,
            history,
            available={"a", "b"} if i < 10 else None,
        )
        assert turn
        item, state = turn
        assert item.id in ("ab" if i < 10 else "cd")
        history.insert(0, item.id)
    assert all(a != b for a, b in pairwise(history))


def test_album_order_honours_start_once_then_follows_capture_date_and_id():
    photos = [photo("b", "A"), photo("a", "A"), photo("unknown", "B")]
    photos[0].taken_at = photos[1].taken_at = datetime(2026, 1, 1, tzinfo=UTC)
    frame = FrameSettings(starting_photo_id="a")
    first = choose(photos, frame, RotationState(), "b", [])
    assert first and first[0].id == "a"
    second = choose(photos, frame, first[1], "a", ["a"])
    assert second and second[0].id == "b"
    third = choose(photos, frame, second[1], "b", ["b", "a"])
    assert third and third[0].id == "unknown"
    assert choose(photos, frame, RotationState.resume(frame, "b"), "b", []) == third
