# shopping_list_optimiser

The household shopping list (README.md): one Docker Compose service running from
`~/shopping_list_optimiser`, which reads `setup.yaml` live from this folder.

- **This repository is public** (QuinRiva/shopping_list_optimiser). Keep out of it the house
  Google account's address, the family's names and anything else that identifies the household:
  the bot account is `KEEP_EMAIL`, and words that name a person belong in the app's own
  "Same as" aliases (its database, under `data/`), not in `setup.yaml`. `ship` scans for keys, not
  for this, so check your diff yourself.
- **`~/shopping_list_optimiser` is the main folder and the running copy**: always on `main`, level
  with GitHub. Don't commit or switch branches there; a hook refuses commits. Work on a branch in a
  worktree (`git -C ~/shopping_list_optimiser worktree add -b <branch> ~/.t3/loom-home/worktrees/shopping_list_optimiser/<branch> origin/main`)
  and land it with the `ship` skill (`~/house/skills/ship/ship`), a PR which you merge yourself once Carl says "ship it"; until then, stop at the open PR (`ship --no-merge`). Carl: "it shouldn't merge until I say ship it, but I want the agent to *do* the merge." A
  `setup.yaml` change is live once it lands; a code change needs `docker compose up -d --build`
  here.
- `data/`, `secrets/` and `.env` stay out of git.
