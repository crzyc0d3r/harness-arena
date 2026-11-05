# Skill: log forensics

Use this recipe whenever a task counts failures from application logs.

1. Fix the time window first and discard every line outside it. The window is half-open:
   the start minute is included, the end minute is not.
2. Count only the severity the task names. `WARN` is not `ERROR`.
3. A retried request logs the same `req=` id more than once. Count each request id once.
4. Translate service names to owners with the mapping file. Never guess an owner.
5. Before finishing, re-open every file you wrote and re-count one service by hand.
