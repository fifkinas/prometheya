---
name: ci-parity
description: Reproduce the CI frontend gate (exact Node major, tsc -b, eslint, vitest, build) locally in Docker, without installing that Node version
---

# Frontend CI parity check

"Green on my machine" says nothing about CI unless the Node major matches. The workflow once hardcoded Node 20 while `package.json` required 22+; `npm ci` installed jsdom 30 / undici 8 anyway (an engine mismatch is only a warning by default) and every run died with

    TypeError: webidl.util.markAsUncloneable is not a function

— an error that names neither Node nor the version. It was unreproducible locally because local was Node 26. Full story: `docs/ci.md`.

The Node major CI actually uses comes from `Frontend/.nvmrc` (read via `node-version-file`; `Frontend/Dockerfile` pins the same major). **Check `.nvmrc` first and put that major in the image tag below.**

Run the whole frontend gate (`scripts/ci/frontend.sh`) against that exact version, without installing it:

```bash
docker run --rm -v "$PWD/Frontend:/src:ro" -w /work node:24 bash -c \
  'cd /src && tar cf - --exclude=./node_modules --exclude=./dist . | (cd /work && tar xf -); \
   cd /work && npm ci && npx tsc -b --force && npm run lint -- --max-warnings=0 && npm test && npm run build'
```

Notes:

- The source is mounted read-only and copied into the container, so local `node_modules/` (built for the host's Node) never contaminates the run.
- `tsc -b --force`, never bare `tsc --noEmit` — the solution-style `tsconfig.json` makes `--noEmit` compile zero files and exit 0.
- This covers the frontend half of CI; the backend half (pytest, migration repairs, backup restore) is in the `/backend-tests` skill.
