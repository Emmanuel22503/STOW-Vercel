#!/usr/bin/env sh
set -eu

OUT_DIR="public"
rm -rf "$OUT_DIR"
mkdir -p "$OUT_DIR/static"

# Copy ONLY public frontend HTML pages and static assets into public/.
# Backend source, Alembic migrations, tests, and local databases are NEVER served statically.
for page in index.html install.html setup.html login.html app.html waybill.html privacy.html terms.html; do
  if [ -f "$page" ]; then
    cp "$page" "$OUT_DIR/$page"
  fi
done

cp -R static/. "$OUT_DIR/static/"

# Serve the PWA service worker from root scope (/sw.js)
if [ -f "static/sw.js" ]; then
  cp "static/sw.js" "$OUT_DIR/sw.js"
fi

echo "Built clean Vercel public frontend output in $OUT_DIR/"
