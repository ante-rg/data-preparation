"""Source-ordered event and round sequences within a prepared observation."""

from collections.abc import Iterator
from dataclasses import dataclass

import pandas as pd

from ..eda.coverage import PlayerView
from ..eda.sessions import round_session_ids


@dataclass(frozen=True)
class RoundBlock:
    """A contiguous same-funding slice of one round session and continuity segment."""

    round_slice: slice
    event_slice: slice
    session_id: int
    continuity_id: int
    funding_source: str


@dataclass(frozen=True)
class SequenceView:
    """One PlayerView and its round topology at a single session threshold.

    Round slices address the original eligible rounds by position. Event slices
    include both endpoint rounds and intervening source events. The full timeline
    also includes leading/trailing events and segments with no eligible rounds.
    """

    player: PlayerView
    gap_minutes: float
    round_event_positions: tuple[int, ...]
    blocks: tuple[RoundBlock, ...]

    @property
    def events(self) -> pd.DataFrame:
        return self.player.events

    @property
    def rounds(self) -> pd.DataFrame:
        return self.player.rounds

    def event_segments(self) -> Iterator[tuple[int, pd.DataFrame]]:
        """Yield (continuity ID, source-ordered events) including the boundary rows."""
        yield from self.events.groupby("_segment", sort=False)


def prepare_sequences(view: PlayerView, gap_minutes: float) -> SequenceView:
    """Index existing rounds without joining across funding switches or sessions."""
    rounds = view.rounds
    if rounds.empty:
        return SequenceView(view, gap_minutes, (), ())

    event_positions = tuple(int(i) for i in view.events.index.get_indexer(rounds.index))
    if event_positions[0] < 0 or any(a >= b for a, b in zip(event_positions, event_positions[1:])):
        raise ValueError("Eligible rounds must map to unique events in source order")

    session_ids = round_session_ids(rounds, gap_minutes)
    funding = rounds.funding_source.tolist()
    segments = rounds["_segment"].tolist()
    starts = [0]
    starts.extend(i for i in range(1, len(rounds))
                  if session_ids[i] != session_ids[i - 1] or funding[i] != funding[i - 1])
    stops = starts[1:] + [len(rounds)]
    blocks = tuple(
        RoundBlock(slice(start, stop), slice(event_positions[start], event_positions[stop - 1] + 1),
                   session_ids[start], segments[start], funding[start])
        for start, stop in zip(starts, stops)
    )
    return SequenceView(view, gap_minutes, event_positions, blocks)
