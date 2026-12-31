"""Propose a turn. Only the output completion callback should persist its state."""

from __future__ import annotations

from hashlib import sha256
from typing import TYPE_CHECKING, Self

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from .models import FrameSettings, Photo


class Deck(BaseModel):
    # The seed, deck name and cycle determine the order of all unseen cards.
    # Storing only successful draws lets new members join the current cycle.
    cycle: int = Field(default=0, ge=0)
    seen: list[str] = Field(default_factory=list)

    def retain(self, members: set[str]) -> None:
        self.seen = [key for key in dict.fromkeys(self.seen) if key in members]

    def draw(
        self,
        members: set[str],
        candidates: set[str],
        seed: str,
        *,
        recent: list[str] | None = None,
        start: str | None = None,
        legacy: list[str] | None = None,
    ) -> str:
        unseen = candidates.difference(self.seen)
        # Album rounds (recent is None) can skip a blocked last turn. Within
        # a photo deck keep any unseen offline or temporarily blocked cards.
        if not unseen and (recent is None or len(self.seen) == len(members)):
            self.cycle += 1
            self.seen.clear()
            unseen = candidates

        # Protect up to half the deck. A longer window can force small decks
        # into an identical order on every cycle. Relax oldest exclusions first.
        window = (recent or [])[: len(members) // 2]
        penalty = {key: index for index, key in enumerate(reversed(window), 1)}
        if start in candidates:
            card = start
        elif not unseen:
            # Keep circulating a small cached subset without losing progress
            # through the full collection when connectivity returns.
            card = min(
                (key for key in self.seen if key in candidates), key=lambda key: penalty.get(key, 0)
            )
            self.seen.remove(card)
        elif legacy and self.cycle == 0:
            rank = {key: index for index, key in enumerate(legacy)}
            card = min(unseen, key=lambda key: (penalty.get(key, 0), rank.get(key, len(rank)), key))
        else:
            prefix = f"{seed}:{self.cycle}:".encode()
            card = min(
                unseen,
                key=lambda key: (penalty.get(key, 0), sha256(prefix + key.encode()).digest()),
            )
        self.seen.append(card)
        return card


class RotationState(BaseModel):
    started: bool = False
    union: Deck = Field(default_factory=Deck)
    albums: Deck = Field(default_factory=Deck)
    decks: dict[str, Deck] = Field(default_factory=dict)

    @classmethod
    def resume(cls, frame: FrameSettings, current_id: str | None) -> Self:
        """Carry the pre-migration cursor over without reapplying an old anchor."""
        state = cls(started=current_id is not None)
        order = frame.shuffle_photo_ids
        if frame.photo_order == "shuffle" and current_id in order:
            state.union.seen = order[: order.index(current_id) + 1]
        return state


def _groups(photos: list[Photo], frame: FrameSettings) -> dict[str, set[str]]:
    groups: dict[str, set[str]] = {key: set() for key in frame.album_ids}
    for photo in photos:
        for album_id in photo.album_ids:
            if album_id in groups:
                groups[album_id].add(photo.id)
    return {key: members for key, members in groups.items() if members}


def _prune(state: RotationState, groups: dict[str, set[str]]) -> None:
    state.albums.retain(set(groups))
    state.decks = {key: deck for key, deck in state.decks.items() if key in groups}
    for key, deck in state.decks.items():
        deck.retain(groups[key])


def _playable_albums(
    groups: dict[str, set[str]], state: RotationState, candidates: set[str]
) -> set[str]:
    playable = {key for key, members in groups.items() if not candidates.isdisjoint(members)}
    pending = playable.difference(state.albums.seen) or playable
    # If the final unseen card is already on the panel via another membership,
    # defer this album within the round before resorting to a previously seen card.
    ready = set()
    for key in pending:
        deck = state.decks.get(key)
        members = groups[key]
        if (
            not deck
            or len(deck.seen) == len(members)
            or not candidates.isdisjoint(members.difference(deck.seen))
        ):
            ready.add(key)
    return ready or pending


def reconcile(photos: list[Photo], frame: FrameSettings, state: RotationState) -> RotationState:
    """Prune permanently ineligible cards. Temporary cache misses are still members."""
    result = state.model_copy(deep=True)
    result.union.retain({photo.id for photo in photos})
    if result.decks:
        _prune(result, _groups(photos, frame))
    return result


def choose(
    photos: list[Photo],
    frame: FrameSettings,
    state: RotationState,
    current_id: str | None,
    recent: list[str],
    *,
    available: set[str] | None = None,
) -> tuple[Photo, RotationState] | None:
    """Choose from eligible photos and newest-first display history, without committing."""
    by_id = {photo.id: photo for photo in photos}
    candidates = set(by_id)
    if available is not None:
        candidates.intersection_update(available)
    if current_id is not None:
        candidates.discard(current_id)
    if not candidates:
        return None

    start = frame.starting_photo_id if not state.started else None
    if frame.photo_order == "album":
        # Keep the existing capture-date and ID ordering, including unknown dates.
        from .selector import eligible_photos

        ordered = [photo.id for photo in eligible_photos(photos, frame)]
        if start in candidates:
            selected = start
        else:
            index = ordered.index(current_id) + 1 if current_id in ordered else 0
            selected = next(key for key in ordered[index:] + ordered[:index] if key in candidates)
        return by_id[selected], RotationState(started=True)

    proposal = state.model_copy(deep=True)
    proposal.started = True
    seed = str(frame.shuffle_seed)
    # Keep a surviving album's progress when the selection shrinks to one.
    if frame.shuffle_mode == "album" and frame.album_ids:
        groups = _groups(photos, frame)
        _prune(proposal, groups)
        playable = _playable_albums(groups, proposal, candidates)
        if not playable:
            return None
        first = next(
            (key for key, ids in groups.items() if start in candidates and start in ids), None
        )
        album = proposal.albums.draw(set(groups), playable, f"{seed}:albums", start=first)
        members = groups[album]
        deck = proposal.decks.setdefault(album, Deck())
        selected = deck.draw(
            members, candidates & members, f"{seed}:photos:{album}", recent=recent, start=start
        )
    else:
        members = set(by_id)
        proposal.union.retain(members)
        selected = proposal.union.draw(
            members, candidates, seed, recent=recent, start=start, legacy=frame.shuffle_photo_ids
        )
    return by_id[selected], proposal
