# 2. Moved shards don't count towards the orphan brake

26.12.2026. Amends section 9 of the [specification](../spec.md), agreed with Chris.

`shiori sync` stops when more than 20% of the shards, and at least 10, belong to no file any more, because that looks like a mistyped pattern. Moving a whole directory orphans its shards as well, although moves are meant to cost nothing.

So a shard counts only if at least one of its hashes appears in no current chunk. After a move all hashes reappear at the new place. After a mistyped pattern they don't, and the brake works as before.
