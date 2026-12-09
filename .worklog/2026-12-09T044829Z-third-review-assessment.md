# Third review: checking three findings before fixing

**Their words:**
OKay , ONe more final feedbacks:

[pasted: their reviewer's table of three findings on commit 57b4c3d, 3 rows. (1) A written "Never run `npm install`" rule stays expired after its line is removed and then restored: the plugin allowed three later attempts. They would reactivate it and restart its violation count. (2) A deleted build line correctly reported as unresolved has disappeared by the next session. They would carry it forward until a valid replacement is given or it is dismissed. (3) Replacing the line with ``Compile with `TODO` `` counted as a repair. They would require positive evidence that the replacement exists: a package.json script, a Make target or an existing path.]

What would you think about my those findings

**What I did:**
- I reproduced all three in a scratch script, using the test helpers in throwaway repos. All three are real:
  - The restored line's rule stays expired, and all three `npm install` attempts were allowed.
  - Nothing is outstanding in the next session.
  - `TODO` counted as the repair.
- I read the code behind each one and gave them my view:
  - **The restored rule:** when the line comes back, the plugin finds the old expired record and skips it.
  - **The repair that disappears:** the list of outdated lines is rebuilt from the current files each session, so a deleted line leaves no trace.
  - **The placeholder:** the check only rejects references it knows are broken. It never asks for a reference it knows works.
- I recommended fixing all three, in the order 1, 3, 2, and gave one caveat for each.
- I changed no project code.

**Files changed:** this entry only.

**Where it stands:** Waiting for them to decide whether I should fix the three findings. The demo video and the submission in the hackathons app are still theirs to do before 09:00 CET.
