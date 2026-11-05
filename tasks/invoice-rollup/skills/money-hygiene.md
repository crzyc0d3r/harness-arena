# Skill: money hygiene

Use this recipe whenever a task aggregates monetary amounts.

1. Drop rows whose status means the money never moved (`cancelled`). Keep `paid` and `pending`.
2. Convert every amount to the reporting currency *before* summing. Never add mixed currencies.
3. Sum at full precision and round once, at the end, to two decimals.
4. Count the rows you kept and report the count next to the totals so a reader can reconcile.
5. Before finishing, re-open every file you wrote and recompute one total by hand.
