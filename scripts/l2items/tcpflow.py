"""Reassembly of one direction of a TCP connection, as a stream that only moves forward.

The game crypt depends on every byte before, so a hole that never fills makes the rest unreadable: the flow is then
marked as a gap and yields nothing more. Sequence numbers are relative to the first captured segment (mod 2**32).
"""
MAX_PENDING = 512  # out-of-order segments waited for before a hole counts as lost


class Reassembler:
    def __init__(self, max_pending: int = MAX_PENDING) -> None:
        self._base: int | None = None
        self._cursor = 0  # next relative byte expected
        self._pending: dict[int, bytes] = {}
        self._max_pending = max_pending
        self.gap = False

    def _rel(self, seq: int) -> int:
        assert self._base is not None
        return ((seq - self._base + 2 ** 31) & 0xFFFFFFFF) - 2 ** 31

    def push(self, seq: int, payload: bytes) -> bytes:
        """The bytes that became contiguous with this segment (possibly none)."""
        if self.gap or not payload:
            return b""
        if self._base is None:
            self._base = seq
        rel = self._rel(seq)
        if rel + len(payload) <= self._cursor:
            return b""  # retransmit, or bytes from before the capture started
        if rel > self._cursor:
            if len(self._pending) >= self._max_pending:
                self.gap = True
                self._pending.clear()
                return b""
            self._pending[rel] = payload
            return b""
        out = bytearray(payload[self._cursor - rel:])
        self._cursor += len(out)
        while self._pending:
            ready = [r for r in self._pending if r <= self._cursor]
            if not ready:
                break
            for r in sorted(ready):
                data = self._pending.pop(r)
                if r + len(data) > self._cursor:
                    out += data[self._cursor - r:]
                    self._cursor = r + len(data)
        return bytes(out)
