#!/usr/bin/env bash
# demo/setup.sh <folder>: builds the small demo project used in the video, from scratch.
# Run it again to reset for another take: it only ever deletes a folder it created itself.
#
# The project: a tiny Node shop that uses pnpm. Its CLAUDE.md says "Run the tests with `pnpm test`",
# but `pnpm test` starts watch mode and fails outside a terminal; `pnpm test:ci` is what works.
# A `bundler` branch (not merged yet) rewrites build.js and moves src/handlers/ to src/routes/.
set -euo pipefail
dest="${1:?usage: demo/setup.sh <folder>}"
if [ -e "$dest" ]; then
  if [ -f "$dest/.git/nsit-demo" ]; then rm -rf "$dest"; else echo "$dest exists and wasn't made by this script; pick another folder"; exit 1; fi
fi
mkdir -p "$dest"
cd "$dest"
git init -q -b main
touch .git/nsit-demo
git config user.name "Demo Dev"
git config user.email "demo@example.invalid"

cat > package.json <<'EOF'
{
  "name": "demo-shop",
  "version": "1.0.0",
  "private": true,
  "packageManager": "pnpm@9.0.0",
  "scripts": {
    "test": "node scripts/watch.js",
    "test:ci": "node --test",
    "build": "node build.js"
  }
}
EOF
mkdir -p scripts src/handlers test
cat > scripts/watch.js <<'EOF'
// `pnpm test` is the developers' watch mode: it needs an interactive terminal.
if (!process.stdin.isTTY) {
  console.error("pnpm test starts watch mode, which needs an interactive terminal.");
  console.error("To run the tests once (CI, scripts, agents), use: pnpm test:ci");
  process.exit(1);
}
require("node:child_process").spawn("node", ["--test", "--watch"], { stdio: "inherit" });
EOF
cat > src/handlers/hello.js <<'EOF'
exports.hello = (name = "world") => `hello, ${name}`;
EOF
cat > test/hello.test.js <<'EOF'
const test = require("node:test");
const assert = require("node:assert");
const { hello } = require("../src/handlers/hello.js");

test("hello greets by name", () => assert.strictEqual(hello("Ada"), "hello, Ada"));
EOF
cat > build.js <<'EOF'
// Bundles the shop. The bundler branch replaces this file.
console.log("built");
EOF
printf 'node_modules/\n' > .gitignore
cat > README.md <<'EOF'
# Demo shop

A tiny shop used to show the never-say-it-twice plugin.
EOF
cat > CLAUDE.md <<'EOF'
# Demo shop

- Run the tests with `pnpm test`.
- Request handlers live in `src/handlers/`.
- Keep handlers small: one exported function each.
EOF
git add -A
git commit -q -m "Demo shop"

git checkout -q -b bundler
git mv src/handlers src/routes
sed -i.bak 's#src/handlers/#src/routes/#' test/hello.test.js && rm test/hello.test.js.bak
cat > build.js <<'EOF'
// Bundles the shop with the new bundler.
console.log("built with the new bundler");
EOF
git add -A
git commit -q -m "New bundler; move handlers to src/routes"
git checkout -q main

echo "Demo project ready in $dest"
echo "Branches: main (current), bundler (not merged yet)"
