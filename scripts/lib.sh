# Shared script functions; use after "cd" to the repository root: source scripts/lib.sh
# .env is read with grep, not "source": values with spaces (e.g. WEBUI_NAME) are not valid shell code.
ENV_FILE="${ENV_FILE:-.env}"

# env_get NAME [DEFAULT] – the first value from .env, or the default when missing or empty
env_get() {
  local v
  v=$(grep -E "^$1=" "$ENV_FILE" 2>/dev/null | head -1 | cut -d= -f2- || true)
  echo "${v:-${2:-}}"
}

# env_set NAME VALUE – overwrites an existing entry or appends a new one (file mode is kept)
env_set() {
  python3 - "$ENV_FILE" "$1" "$2" <<'PY'
import pathlib, re, sys
path, key, val = sys.argv[1:]
p = pathlib.Path(path)
text = p.read_text() if p.exists() else ""
pattern = rf"^{re.escape(key)}=.*$"
if re.search(pattern, text, flags=re.M):
    text = re.sub(pattern, lambda _: f"{key}={val}", text, flags=re.M)
else:
    text += ("\n" if text and not text.endswith("\n") else "") + f"{key}={val}\n"
p.write_text(text)
PY
}
