#!/bin/bash
# Clean Docker-generated artifacts and fix project permissions.
#
# No sudo required: since #886 the dev containers run as the host UID/GID, so
# bind-mounted artifacts (.svelte-kit, build, __pycache__, data/logs) are owned
# by the host user and this script can remove them directly.
#
# Backward compatibility: if invoked via sudo (e.g. an old `sudo make
# fix-permissions` muscle memory), it still chowns the tree back to the
# invoking user — useful to clear legacy root-owned files from pre-#886 checkouts.
#
# Usage: bash scripts/fix-permissions.sh   (no sudo needed)

set -e

PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
echo "Project root: $PROJECT_ROOT"
cd "$PROJECT_ROOT"

# Detect the target user. When run via sudo, prefer the invoking user; otherwise
# use the current (non-root) user.
if [ -n "$SUDO_USER" ] && [ "$(id -u)" -eq 0 ]; then
    CURRENT_USER="$SUDO_USER"
    RUNNING_AS_ROOT=1
else
    CURRENT_USER=$(whoami)
    RUNNING_AS_ROOT=0
fi
CURRENT_GROUP=$(id -gn "$CURRENT_USER" 2>/dev/null || echo "$CURRENT_USER")
CURRENT_UID=$(id -u "$CURRENT_USER" 2>/dev/null || id -u)
CURRENT_GID=$(id -g "$CURRENT_USER" 2>/dev/null || id -g)

echo "Target user: $CURRENT_USER ($CURRENT_UID:$CURRENT_GROUP), running as $([ "$RUNNING_AS_ROOT" = 1 ] && echo root || echo non-root)"

# Remove Python caches (owned by the caller — no sudo needed).
echo "Removing __pycache__ directories..."
find "$PROJECT_ROOT" -type d -name "__pycache__" -prune -exec rm -rf {} + 2>/dev/null || true
echo "Removing coverage data..."
find "$PROJECT_ROOT" -name ".coverage" -delete 2>/dev/null || true
find "$PROJECT_ROOT" -type d -name ".pytest_cache" -prune -exec rm -rf {} + 2>/dev/null || true

# Remove and recreate .svelte-kit / build (owned by the caller — no sudo needed).
BAD_DIRS=""
for dir in frontend/.svelte-kit frontend/build; do
    if [ -d "$PROJECT_ROOT/$dir" ]; then
        echo "Removing $dir..."
        if [ -w "$PROJECT_ROOT/$dir" ]; then
            rm -rf "$PROJECT_ROOT/$dir"
        elif [ "$RUNNING_AS_ROOT" = 1 ]; then
            rm -rf "$PROJECT_ROOT/$dir"
        else
            # Foreign-owned dir (pre-#886 checkout or a container run without
            # the dev overlay): a non-root caller cannot delete it. Report and
            # let the one-time sudo path handle it.
            echo "  ⚠ $dir is not writable by $CURRENT_USER (foreign-owned)."
            ROOT_OWNED=1
            BAD_DIRS="$BAD_DIRS $dir"
        fi
    fi
done

# npm ci / vite run against frontend/node_modules (anonymous volume in dev,
# but a real host dir for host-side runs and under docker-compose.e2e-ci.yml),
# and the api/worker bind-mount ./data — both crash EACCES when foreign-owned
# (#2123). These are never removed here, only checked for writability; the
# chown pass below repairs whatever the caller owns.
for dir in frontend/node_modules data; do
    if [ -d "$PROJECT_ROOT/$dir" ] && [ ! -w "$PROJECT_ROOT/$dir" ]; then
        echo "  ⚠ $dir is not writable by $CURRENT_USER (foreign-owned)."
        ROOT_OWNED=1
        BAD_DIRS="$BAD_DIRS $dir"
    fi
done

mkdir -p "$PROJECT_ROOT/frontend/.svelte-kit" 2>/dev/null || true

# Fix ownership. As root (sudo) we can chown the whole tree; as a normal user we
# only chown what we own (best-effort) — which is everything in a post-#886 dev
# checkout. chown silently skips files the caller doesn't own.
echo "Setting ownership to $CURRENT_USER:$CURRENT_GROUP..."
for dir in api worker ai-service frontend data; do
    [ -d "$PROJECT_ROOT/$dir" ] && chown -R "$CURRENT_USER:$CURRENT_GROUP" "$PROJECT_ROOT/$dir" 2>/dev/null || true
done

chmod -R 755 "$PROJECT_ROOT/frontend/.svelte-kit" 2>/dev/null || true
chmod -R 755 "$PROJECT_ROOT/frontend/build" 2>/dev/null || true

# Re-check after the chown pass: entries the caller did not own are still not
# writable and need the one-time sudo path.
for dir in frontend/.svelte-kit frontend/build frontend/node_modules data; do
    if [ -d "$PROJECT_ROOT/$dir" ] && [ ! -w "$PROJECT_ROOT/$dir" ]; then
        case " $BAD_DIRS " in
            *" $dir "*) ;;
            *) ROOT_OWNED=1; BAD_DIRS="$BAD_DIRS $dir" ;;
        esac
    fi
done

if [ "${ROOT_OWNED:-0}" = 1 ]; then
    echo ""
    echo "⚠ Found foreign-owned files (pre-#886 checkout, or a container ran without the dev overlay)."
    echo "  One-time cleanup (run once, then never again):"
    echo "    sudo chown -R \"$CURRENT_UID:$CURRENT_GID\"$BAD_DIRS"
    echo "  Future 'make dev' runs will not create foreign-owned files (#886), and"
    echo "  make dev pre-flight (scripts/check_dev_permissions.sh) fails fast with this hint."
else
    echo "✓ Permissions and artifacts cleaned for user: $CURRENT_USER"
fi
echo "Now run: make dev"
