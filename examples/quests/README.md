# Example: 200 quests

Invented quests for a role-playing game, indexed with Shiori by a chunker of ten lines, [quest.py](.shiori/chunkers/quest.py). The vectors and the test questions' vectors are committed, so this runs without a provider or key:

```sh
shiori eval
shiori search "In welcher Quest habe ich beim Wirt in der Taverne ein Bier bestellt?"
```

The questions in [eval.toml](.shiori/eval.toml) avoid the words of the quests on purpose, and some are German. By meaning, 17 of 20 find their quest among the first five; by words, 1 does. The three misses are left in as they are.
