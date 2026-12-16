# Eval Results

- Baseline: 13 of 17 passed (76%), 'runs/2026-12-16_10-47-52.json'
- After the fix: 20 of 20 passed (100%), 'runs/2026-12-16_11-47-21.json' (3 more questions than the baseline: the two breakdown questions and the month question now run)


## What changed?
So I need to change a couple of things, since some of the questions did not pass on the first round - 3 questions.

Then some of the questions the eval said it "Failed" were correct, but the answer did not tied with the evaluation itself, although the background information was corrected (2 out of the 4 failed questions).

For the real 2 questions that were an error it was connected with definitions on the semantic layer, on what to expect in terms of active users and on the today's date. Once this layer was fixed, the bot was able to answer all the questions.
