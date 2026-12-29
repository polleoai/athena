"""Soft delete, full-state snapshot, and restore for kb operations.

Every destructive command snapshots ALL affected files (deleted + modified)
before making changes. kb undo restores the full prior state, and first copies
whatever it is about to replace to .kb-trash/.undone/<time>_before-undo/: text
written since the operation is never lost.

Deleted files go to .kb-trash/{timestamp}_{operation}/ and stay for 30 days.
kb purge removes batches older than 30 days.

Usage:
    from snapshot import trash_files, snapshot_files, restore_last, purge_old, list_trash
"""

import atexit, calendar, filecmp, hashlib, os, re, shutil, sys, json, time, glob

import audit  # #180: every destructive path below is logged
import safe_write  # Security Rule 2: nothing is written outside the vault
import url_status  # a restored page's URL must not stay `removed`
from path_identity import inside, same_path  # 12-20: compare by identity


TRASH_DIR = '.kb-trash'

# Two batch shapes live in .kb-trash/:
#   this module's:  YYYYMMDD_HHMMSS_mmm_<op>/ (LOCAL time) with manifest.json,
#                   deleted/<rel> and modified/<rel>;
#   the plugin's (before #180 moved it onto bin/kb):
#                   YYYYMMDDTHHMMSS_kb-<verb>/ (UTC, from toISOString) holding
#                   the vault-relative files directly, no manifest.
# "The latest" is decided by real time across both, never by name order: on
# the same day '_' sorts after 'T', so name order always picked a Python
# batch over a newer plugin bundle, and the CLI skipped plugin bundles.
_PY_BATCH_RE = re.compile(r'^(\d{8}_\d{6})_(\d{3})_')
_JS_BUNDLE_RE = re.compile(r'^(\d{8}T\d{6})_kb-([a-z][a-z-]*)$')


def _batch_epoch(name):
    """Seconds since the epoch the batch was made, or None if the name is
    neither shape."""
    m = _PY_BATCH_RE.match(name)
    if m:
        try:
            return time.mktime(time.strptime(m.group(1), '%Y%m%d_%H%M%S')) + int(m.group(2)) / 1000
        except (ValueError, OverflowError):
            return None
    m = _JS_BUNDLE_RE.match(name)
    if m:
        try:
            return calendar.timegm(time.strptime(m.group(1), '%Y%m%dT%H%M%S'))
        except (ValueError, OverflowError):
            return None
    return None


def _plugin_manifest(name, path):
    """A manifest-shaped view of a plugin bundle (it has none on disk)."""
    m = _JS_BUNDLE_RE.match(name)
    files = []
    for dirpath, _dirs, fnames in os.walk(path):
        for fn in fnames:
            files.append(os.path.relpath(os.path.join(dirpath, fn), path))
    return {
        'timestamp': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(_batch_epoch(name))),
        'operation': m.group(2),
        'description': f"plugin kb-{m.group(2)} (no manifest)",
        'deleted': sorted(files), 'modified': [], 'created': [],
        'status': 'complete', 'plugin_bundle': True,
    }


def _ordered_batches(trash_root):
    """[(name, path)] of both shapes, oldest first by real time."""
    out = []
    for path in glob.glob(os.path.join(trash_root, '*')):
        name = os.path.basename(path)
        epoch = _batch_epoch(name)
        if os.path.isdir(path) and epoch is not None:
            out.append((epoch, name, path))
    return [(n, p) for _e, n, p in sorted(out)]


def _rel_in(kb_root, filepath, _listings=None):
    """filepath relative to kb_root, named the way kb_root is spelled (a file
    named through another letter case of the vault would otherwise be filed as
    ../../<other spelling>/..., outside the batch: review 12-20); None if it
    isn't in the vault."""
    from path_identity import respell
    rp = respell(filepath, kb_root, _listings)
    if rp is None:
        return None
    rel = os.path.relpath(rp, os.path.abspath(kb_root))
    return None if rel == os.curdir or rel.split(os.sep)[0] == os.pardir else rel


def _validate_path(kb_root, rel_path):
    """Ensure a relative path names something within kb_root: not kb_root itself (a
    batch naming "." had undo delete the vault) and not the trash. Returns True if safe."""
    from path_identity import inside  # by identity: case may differ (12-20)
    # Plain relative names only: every rel this module writes is one, and "a/../../b" would
    # make sense at one place (the vault) and lead elsewhere at another (the trash).
    if not isinstance(rel_path, str) or "\0" in rel_path or os.path.isabs(rel_path) or os.pardir in rel_path.replace("\\", "/").split("/"):
        return False
    p = os.path.join(kb_root, rel_path)
    return (inside(p, kb_root, strict=True) and safe_write.is_safe(kb_root, p)
            and not inside(p, os.path.join(kb_root, TRASH_DIR)))


def _named(manifest, key):
    """The file names a manifest lists under `key`; anything that isn't one is left out
    (a batch can come with someone else's vault)."""
    v = manifest.get(key)
    return [r for r in v if isinstance(r, str)] if isinstance(v, list) else []


def _read_manifest(path):
    """A batch's manifest as a dict whose lists hold only names, or None if it isn't one."""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            m = json.load(f)
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(m, dict):
        return None
    for key in ('deleted', 'modified', 'created', 'files'):
        if key in m:
            m[key] = _named(m, key)
    return m


def _batch_path(kb_root, operation):
    """Create a unique batch directory in trash."""
    trash_root = os.path.join(kb_root, TRASH_DIR)
    safe_write.makedirs(kb_root, trash_root)
    # Millisecond timestamp + counter to avoid collisions
    ts = time.strftime('%Y%m%d_%H%M%S')
    ms = str(int(time.time() * 1000) % 1000).zfill(3)
    batch_name = f"{ts}_{ms}_{operation}"
    batch = os.path.join(trash_root, batch_name)
    # Handle rare collision
    counter = 0
    while os.path.exists(batch):
        counter += 1
        batch = os.path.join(trash_root, f"{batch_name}_{counter}")
    os.mkdir(batch)  # vault-write-ok: a new name in the trash folder checked above
    return batch


def snapshot_files(kb_root, files_to_delete, files_to_modify, operation="remove", description="",
                   reason=None):
    """Full-state snapshot: move deleted files to trash, copy modified files for undo.

    This is the primary function for destructive commands. It:
    1. Writes the manifest FIRST (so crash recovery knows what was planned)
    2. Copies modified files to the batch (for undo of reference cleanup)
    3. Moves deleted files to the batch

    Args:
        kb_root: KB root directory
        files_to_delete: list of absolute paths to move to trash
        files_to_modify: list of absolute paths that will be edited (copied for undo)
        operation: command name
        description: what happened
        reason: why it was allowed, for the audit log ("user-confirmed",
            "--yes", ...); None = the caller has no prompt to report
    Returns:
        batch_path
    """
    # Validate all paths stay within KB root, before the batch folder exists
    all_files = list(files_to_delete) + list(files_to_modify)
    rels, listings = {}, {}
    for filepath in all_files:
        rel = _rel_in(kb_root, filepath, listings)
        if rel is None or not _validate_path(kb_root, rel):
            raise safe_write.EscapesVault(filepath, "Path escapes KB root")
        rels[filepath] = rel
    batch = _batch_path(kb_root, operation)

    # Step 1: Write manifest BEFORE any file operations
    manifest = {
        'timestamp': time.strftime('%Y-%m-%d %H:%M:%S'),
        'operation': operation,
        'description': description,
        'deleted': [],
        'modified': [],
        'created': [],  # files created by the operation (deleted on undo)
        'status': 'started',
    }
    if os.environ.get(RUN_ID):
        manifest['run'] = os.environ[RUN_ID]
    manifest_path = os.path.join(batch, 'manifest.json')
    _write_manifest(kb_root, manifest_path, manifest)

    # Step 2: Copy modified files (so undo can restore their pre-edit state)
    for filepath in files_to_modify:
        if not os.path.exists(filepath):
            continue
        rel = rels[filepath]
        dest = os.path.join(batch, 'modified', rel)
        safe_write.makedirs(kb_root, os.path.dirname(dest))
        safe_write.copy(kb_root, filepath, dest, as_is=True)
        manifest['modified'].append(rel)

    # Step 3: Move deleted files to trash
    for filepath in files_to_delete:
        if not os.path.exists(filepath):
            continue
        rel = rels[filepath]
        dest = os.path.join(batch, 'deleted', rel)
        safe_write.makedirs(kb_root, os.path.dirname(dest))
        safe_write.move(kb_root, filepath, dest, as_is=True)
        manifest['deleted'].append(rel)

    # Step 4: Mark manifest as complete
    manifest['status'] = 'complete'
    _write_manifest(kb_root, manifest_path, manifest)

    audit.record(kb_root, f"kb {operation}", description or operation, "allow", reason,
                 default_reason="no prompt (command ran as invoked)",
                 files=len(manifest['deleted']) + len(manifest['modified']),
                 batch=os.path.relpath(batch, kb_root))
    _open_batches[batch] = kb_root
    return batch


def _write_manifest(kb_root, manifest_path, manifest):
    safe_write.replace_text(kb_root, manifest_path, json.dumps(manifest, indent=2))


# What each page held when its operation ended, so undo can tell a page the user
# edited since from one it only has to put back. Recorded when the command exits.
_open_batches: dict = {}


def _digest(path):
    """What `path` holds: a hash of a file, of a link's target, or of a folder's files; None if nothing is there."""
    h = hashlib.sha256()
    if os.path.islink(path):
        h.update(b"link\0" + os.fsencode(os.readlink(path)))
    elif os.path.isdir(path):
        for dirpath, dirs, files in os.walk(path):
            dirs.sort()
            for n in sorted(files):
                p = os.path.join(dirpath, n)
                h.update(os.fsencode(os.path.relpath(p, path)) + b"\0" + (_digest(p) or "").encode())
    elif os.path.exists(path):
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    else:
        return None
    return h.hexdigest()


def seal_batches():
    """Record in each batch of this run what the operation left behind. Only undo's
    message depends on it: undo copies what it replaces either way."""
    for batch, kb_root in list(_open_batches.items()):
        _open_batches.pop(batch, None)
        manifest_path = os.path.join(batch, 'manifest.json')
        try:
            with open(manifest_path, encoding='utf-8') as f:
                manifest = json.load(f)
            rels = set(manifest.get('modified', [])) | set(manifest.get('created', [])) | set(manifest.get('deleted', []))
            manifest['after'] = {r: _digest(os.path.join(kb_root, r)) for r in sorted(rels)}
            _write_manifest(kb_root, manifest_path, manifest)
        except (OSError, ValueError, TypeError, AttributeError):
            continue


atexit.register(seal_batches)


def mark_created(kb_root, batch_path, filepath):
    """Mark a file as newly created so undo can delete it."""
    manifest_path = os.path.join(batch_path, 'manifest.json')
    if not os.path.exists(manifest_path):
        return
    with open(manifest_path, 'r') as f:
        manifest = json.load(f)
    rel = os.path.relpath(filepath, kb_root)
    if rel not in manifest.get('created', []):
        manifest.setdefault('created', []).append(rel)
    _write_manifest(kb_root, manifest_path, manifest)


def trash_into(kb_root, batch_path, files):
    """Move `files` to trash in an existing batch (one operation, one undo:
    12-20, kb ungroup's hub went to a second batch that one undo restored alone)."""
    manifest_path = os.path.join(batch_path, 'manifest.json')
    with open(manifest_path, 'r') as f:
        manifest = json.load(f)
    for filepath in files:
        if not os.path.exists(filepath):
            continue
        rel = _rel_in(kb_root, filepath)
        if rel is None or not _validate_path(kb_root, rel):
            raise safe_write.EscapesVault(filepath, "Path escapes KB root")
        dest = os.path.join(batch_path, 'deleted', rel)
        safe_write.makedirs(kb_root, os.path.dirname(dest))
        safe_write.move(kb_root, filepath, dest, as_is=True)
        if rel not in manifest['deleted']:
            manifest['deleted'].append(rel)
    _write_manifest(kb_root, manifest_path, manifest)
    # #180: every destructive path is logged; the batch's own entry was written
    # before these moved (review 12-20).
    audit.record(kb_root, f"kb {manifest.get('operation', 'trash')}", manifest.get('description') or "trash",
                 "allow", None, default_reason="no prompt (command ran as invoked)",
                 files=len(files), batch=os.path.relpath(batch_path, kb_root))


def trash_files(kb_root, files, operation="remove", description="", reason=None):
    """Simple trash: move files without tracking modified files. For backward compat."""
    return snapshot_files(kb_root, files_to_delete=files, files_to_modify=[],
                         operation=operation, description=description, reason=reason)


def restore_last(kb_root, reason=None):
    """Restore the most recent trash batch. Returns (success, message)."""
    trash_root = os.path.join(kb_root, TRASH_DIR)
    if not os.path.exists(trash_root):
        return False, "No trash found. Nothing to undo."

    # Issue #143: filter to directories whose name starts with the
    # timestamp prefix used by snapshot_files (`YYYYMMDD_HHMMSS_NNN_<op>`).
    # A stray `.kb-trash/wiki/` (or any non-batch directory created by an
    # ingest mishap) would otherwise sort lexicographically last and
    # poison every undo with "No manifest in wiki".
    # Both shapes, ordered by real time (see _ordered_batches).
    batches = [p for _n, p in _ordered_batches(trash_root)]
    if not batches:
        return False, "Trash is empty. Nothing to undo."

    # Issue #143: skip-and-continue rather than fatal-fail when a batch
    # has no manifest. A manifest-less batch is unrecoverable; the user
    # should still be able to undo through earlier real batches.
    batch = None
    manifest = None
    skipped = []
    for candidate in reversed(batches):
        if _JS_BUNDLE_RE.match(os.path.basename(candidate)):
            return _restore_plugin_bundle(kb_root, candidate, reason)
        manifest_path = os.path.join(candidate, 'manifest.json')
        if not os.path.exists(manifest_path):
            skipped.append(os.path.basename(candidate))
            continue
        manifest = _read_manifest(manifest_path)
        if not manifest:  # as list_trash tells it
            skipped.append(os.path.basename(candidate))
            continue
        batch = candidate
        break

    if batch is None:
        msg = "No restorable batches found in trash."
        if skipped:
            msg += f" Skipped {len(skipped)} without a readable manifest: {', '.join(skipped[:3])}"
        return False, msg

    if manifest.get('status') != 'complete':
        return False, f"Batch {os.path.basename(batch)} has status '{manifest.get('status')}' (incomplete operation). Manual recovery needed."

    if manifest.get('unfinished'):  # kb lint was stopped half way: its copies are all there
        manifest.update(_stopped(batch))

    # What undo will do, decided before anything is touched.
    drops, puts, conflicts = [], [], []
    deleted = _named(manifest, 'deleted') or _named(manifest, 'files')
    for rel in deleted:
        if not _validate_path(kb_root, rel):
            conflicts.append(f"{rel} (path escapes KB root — skipped)")
            continue
        # Check old format (files in batch root) vs new format (files in deleted/ subdir)
        # (lexists: a page that is a link, whose relative target doesn't resolve from the trash)
        src = os.path.join(batch, 'deleted', rel)
        if not os.path.lexists(src):
            src = os.path.join(batch, rel)  # old format fallback
        dest = os.path.join(kb_root, rel)
        if os.path.lexists(src):
            if os.path.lexists(dest):
                conflicts.append(f"{rel} (exists — overwritten)")
            puts.append((rel, src, dest))
        else:
            conflicts.append(f"{rel} (not in the trash, so not restored)")
    if skipped:
        conflicts.append(f"passed over, no readable manifest: {', '.join(skipped[:3])}")
    restored = len(puts)
    # Files the operation created go. First, so a rename that only changed letter
    # case doesn't delete the page it just restored: on the Mac's disk both names
    # are one file.
    for rel in _named(manifest, 'created'):
        if _validate_path(kb_root, rel) and os.path.lexists(os.path.join(kb_root, rel)):
            drops.append((rel, os.path.join(kb_root, rel)))
    for rel in _named(manifest, 'modified'):
        if not _validate_path(kb_root, rel):
            continue
        src = os.path.join(batch, 'modified', rel)
        if os.path.exists(src):
            # a page that is a link inside the vault: the operation wrote the page it points to
            puts.append((rel, src, safe_write.real_target(kb_root, os.path.join(kb_root, rel))))
    modified_restored = len(puts) - restored

    ok, told = _replace_all(kb_root, os.path.basename(batch), drops, puts, manifest.get('after'))
    if not ok:
        return False, told

    # Set the batch aside instead of deleting it (athena-29): its copies are the
    # only proof that each restored file equals its pre-operation bytes (12-03,
    # the #53 backfill's undo could not be proven). .undone/ matches no batch
    # name, so a later undo or kb trash never sees it; purge ages it out.
    _set_aside(trash_root, batch, manifest)

    desc = manifest.get('description', manifest.get('operation', '?'))
    ts = manifest.get('timestamp', '?')
    msg = f"Restored {restored} deleted + {modified_restored} modified files from: {desc} ({ts})"
    if conflicts:
        msg += f"\nNotes: {'; '.join(conflicts)}"
    msg += told + _older_refresh_note(trash_root, os.path.basename(batch))
    url_status.revive_removed(kb_root, only=deleted)
    audit.record(kb_root, "kb undo", f"restored {desc} ({ts})", "allow", reason,
                 files=restored + modified_restored, batch=os.path.relpath(batch, kb_root))
    return True, msg


UNDONE_DIR = ".undone"


def _copy_one(src, dest):
    """Copy a file, a folder or a link (as a link) to a new name."""
    if os.path.isdir(src) and not os.path.islink(src):
        shutil.copytree(src, dest, symlinks=True)  # vault-write-ok: the callers check dest's folder and clear dest
    else:
        shutil.copy2(src, dest, follow_symlinks=False)  # vault-write-ok: as above


def _put(out, data):
    out.write(data)


def _copy_checked(src, dest):
    """_copy_one, read back and compared; returns what _digest says of it. Through one open file:
    macOS takes 1 to 2 ms to open a file just written, and lint copies thousands."""
    if os.path.islink(src) or not os.path.isfile(src):
        _copy_one(src, dest)
        d = _digest(src)
        if _digest(dest) != d:
            raise OSError(f"the copy of {src} is not the same")
        return d
    was, now = hashlib.sha256(), hashlib.sha256()
    with open(src, "rb") as f, open(dest, "x+b") as out:  # vault-write-ok: a new name in the batch folder
        for chunk in iter(lambda: f.read(1 << 20), b""):
            was.update(chunk)
            _put(out, chunk)
        out.flush()
        out.seek(0)
        for chunk in iter(lambda: out.read(1 << 20), b""):
            now.update(chunk)
    if was.digest() != now.digest():
        raise OSError(f"the copy of {src} is not the same as the file")
    shutil.copystat(src, dest)
    return was.hexdigest()


def _drop(kb_root, dest):
    """Delete what is at `dest`. Its folder is checked again each time: a restored link can
    have turned it into a way out of the vault since undo planned this."""
    if os.path.isdir(dest) and not os.path.islink(dest):
        safe_write.rmtree(kb_root, dest)
    elif os.path.lexists(dest):
        safe_write.remove(kb_root, dest)


def _same_entry(a, b):
    try:
        x, y = os.lstat(a), os.lstat(b)
    except OSError:
        return False
    return bool(x.st_ino) and (x.st_dev, x.st_ino) == (y.st_dev, y.st_ino) and os.path.basename(a).casefold() == os.path.basename(b).casefold()


def _put_back(kb_root, src, dest):
    """Restore by copy, never by move: the batch set aside after an undo is the
    proof of what was restored (review, 12-04: moved files left none). Whatever is
    in the way is replaced, as a move replaced it (review 2): a folder too, since
    copying into one would nest the restored folder inside it."""
    safe_write.makedirs(kb_root, os.path.dirname(dest))
    _drop(kb_root, dest)
    if os.path.lexists(dest):
        raise OSError(f"{dest} is still there")
    _copy_one(src, dest)


def _keep_dir(kb_root, name, label="before-undo"):
    """A new folder in .undone/ for what an undo, or a repair, replaces. Named like a batch, so purge ages it out."""
    undone = os.path.join(kb_root, TRASH_DIR, UNDONE_DIR)
    safe_write.makedirs(kb_root, undone)
    now = time.time()
    base = f"{time.strftime('%Y%m%d_%H%M%S', time.localtime(now))}_{int(now * 1000) % 1000:03d}_{label}"
    n, path = 0, os.path.join(undone, base)
    while os.path.lexists(path):
        n += 1
        path = os.path.join(undone, f"{base}_{n}")
    os.mkdir(path)  # vault-write-ok: a new name in the folder checked above
    return path


def _generated(rel, copy=None, now=None):
    """Whether a check writes this file anew each time: alone it is no reason to keep a batch. A
    _Contents.md is, as long as the user wrote nothing around its list and nothing but links to
    pages went from it."""
    rel = rel.replace(os.sep, "/")
    if rel in ("wiki/dashboards/All Pages.md", "inbox/URL Tracker.md"):
        return True
    if rel.split("/")[-1] != "_Contents.md":
        return False
    if copy is None:
        return True  # lint made it
    try:
        from config import marker
        block = re.compile(r"[\s\S]*?".join(re.escape(m) for m in marker("contents")))
        with open(copy, encoding="utf-8") as a, open(now, encoding="utf-8") as b:
            old, new = a.read(), b.read()
        gone = set(old.splitlines()) - set(new.splitlines())
        return block.sub("", old).split() == block.sub("", new).split() and all(
            re.fullmatch(r"\s*|- \[\[[^\[\]]*\]\]|_Empty\._|### Members \(\d+ total, auto-maintained\)", x) for x in gone)
    except (OSError, UnicodeDecodeError):
        return False


RUN_ID = "ATHENA_LINT_RUN"  # marks the batches of this run's own steps (snapshot_files writes it down)


class keep_copies:
    """From now until the program ends, every file of the vault is copied as it was before
    anything changes, moves or removes it; a change whose copy fails doesn't happen. For
    `kb lint`, whose repairs rewrite pages in place (review 12-23: a sentence with a link to a
    page that didn't exist yet was gone, with no copy).

    undo=True: the copies are one batch, so one `kb undo` gives every file back as it was, and
    what this run made goes. undo=False (a check nobody typed): they go to .undone/, so `kb undo`
    still means the user's last command. `kb purge` ages out both.

    A file has one name here, its real place in the vault: through a linked folder it once had
    two, and undo put the half-repaired one back (review 5)."""

    def __init__(self, kb_root, operation, undo):
        self.root, self.operation, self.undo = kb_root, operation, undo
        self.real = os.path.realpath(kb_root)
        self.folder, self.rels, self.made, self.done = None, {}, set(), False
        self.was, self.after = {}, {}  # rel -> the checksum of its copy, and of what is there at the end
        self._dirs, self._listings = {}, {}
        self.run = os.environ[RUN_ID] = f"{os.getpid()}-{time.time_ns()}"
        safe_write.before_change = self.keep
        atexit.register(self.close)

    def _rel(self, path):
        """`path` by its folder's real place in the vault, spelled as on disk; None for Athena's own files."""
        d, name = os.path.split(os.path.abspath(path))
        if d not in self._dirs:
            real = os.path.realpath(d)
            at = "" if real == self.real else _rel_in(self.real, real, self._listings)
            self._dirs[d] = at if at is None or at.split(os.sep)[0] not in (TRASH_DIR, ".athena") else None
        at = self._dirs[d]
        if at is None or (not at and name in (TRASH_DIR, ".athena")):
            return None
        rel = _rel_in(self.real, os.path.join(self.real, at, name), self._listings)
        names = self._listings.get(os.path.dirname(os.path.join(self.real, rel))) if rel else None
        if names is not None and os.path.basename(rel) not in names:
            names.append(os.path.basename(rel))
        return rel

    def _known(self, rel):
        """Copied already, or made by this run (itself or a folder above it)."""
        if rel in self.rels:
            return True
        while rel:
            if rel in self.made:
                return True
            rel = os.path.dirname(rel)
        return False

    def keep(self, _root, path):
        rel = self._rel(path)
        if rel is None or self._known(rel):
            return
        if os.path.isdir(path) and not os.path.islink(path):
            for d, _dirs, files in os.walk(path):
                for n in files:
                    self.keep(_root, os.path.join(d, n))
        elif os.path.lexists(path):
            self._copy(rel, path)
        else:
            self._make(rel)

    def _open(self):
        if self.folder is None:
            self.folder = _batch_path(self.root, self.operation) if self.undo else _keep_dir(self.root, None, f"before-{self.operation}")
            self._manifest([], [], [], unfinished=True)

    def _copy(self, rel, path):
        hook, safe_write.before_change = safe_write.before_change, None  # its own writes
        try:
            self._open()
            copy, part = os.path.join(self.folder, "modified", rel), os.path.join(self.folder, "part")
            safe_write.makedirs(self.root, os.path.dirname(copy))
            if os.path.lexists(part):
                safe_write.remove(self.root, part)
            self.was[rel] = _copy_checked(path, part)
            safe_write.rename(self.root, part, copy)  # under its name only when it is whole
            self.rels[rel] = copy
        finally:
            safe_write.before_change = hook

    def _make(self, rel):
        hook, safe_write.before_change = safe_write.before_change, None
        try:
            self._open()
            with safe_write.open_in(self.root, os.path.join(self.folder, "made"), "a", encoding="utf-8") as f:
                f.write(json.dumps(rel) + "\n")  # for an undo after a run that was stopped
            self.made.add(rel)
        finally:
            safe_write.before_change = hook

    def absorb(self):
        """Take in the batches this run's other steps made (kb rename, kb merge), right after
        each: what they hold was the state before them, and this batch then covers it."""
        for _name, batch in _ordered_batches(os.path.join(self.root, TRASH_DIR)):
            m = _read_manifest(os.path.join(batch, "manifest.json")) if batch != self.folder else None
            if not m or m.get("run") != self.run or m.get("status") != "complete":
                continue
            for key in ("deleted", "modified"):
                for rel in _named(m, key):
                    src = os.path.join(batch, key, rel)
                    if not _validate_path(self.root, rel) or not os.path.lexists(src):
                        continue
                    whole = os.path.isdir(src) and not os.path.islink(src)
                    for part in ([os.path.relpath(os.path.join(d, n), src) for d, _s, fs in os.walk(src) for n in fs] if whole else [""]):
                        at = self._rel(os.path.join(self.root, rel, part) if part else os.path.join(self.root, rel))
                        if at and not self._known(at):
                            self._copy(at, os.path.join(src, part) if part else src)
            for rel in _named(m, "created"):
                at = self._rel(os.path.join(self.root, rel)) if _validate_path(self.root, rel) else None
                if at and not self._known(at):
                    self._make(at)
            _open_batches.pop(batch, None)
            hook, safe_write.before_change = safe_write.before_change, None
            try:
                safe_write.rmtree(self.root, batch)
            finally:
                safe_write.before_change = hook
            self._dirs, self._listings = {}, {}

    def _now(self, rel):
        """The file's place if the vault has it under exactly this name (a rename can change only letter case)."""
        p = os.path.join(self.root, rel)
        d = os.path.dirname(p)
        if d not in self._listed:
            try:
                self._listed[d] = set(os.listdir(d))
            except OSError:
                self._listed[d] = set()
        return p if os.path.basename(p) in self._listed[d] or (os.path.lexists(p) and _rel_in(self.root, p) == rel) else None

    def _manifest(self, deleted, modified, created, unfinished=False):
        now = time.strftime('%Y-%m-%d %H:%M:%S')
        m = {'timestamp': now, 'operation': self.operation if self.undo else f'before-{self.operation}',
             'description': f'kb {self.operation}: every file it changed, as it was', 'deleted': deleted, 'modified': modified, 'created': created, 'status': 'complete'}
        if unfinished:  # the run may be stopped before it can say what the folder holds
            m['unfinished'] = True
        elif self.undo:
            m['after'] = {r: self.after[r] if r in self.after else _digest(os.path.join(self.root, r)) for r in deleted + modified + created}
        if not self.undo:
            m['undone_at'] = now
        _write_manifest(self.root, os.path.join(self.folder, 'manifest.json'), m)

    def close(self):
        """Drops the copies of files that ended up as they were and names the rest in the
        manifest. Returns (folder, the names it holds)."""
        if self.done:
            return self.folder, sorted(self.rels)
        self.done = True
        safe_write.before_change = None
        try:
            if self.undo:
                self.absorb()
            self._finish()
        except OSError as e:
            print(f"  WARNING: this check could not finish its list of changes ({e}). `kb undo` still has the copies in {self.folder}", file=sys.stderr)
        return self.folder, sorted(self.rels)

    def _finish(self):
        self._listed = {}
        own = set()
        for rel, copy in list(self.rels.items()):
            now = self._now(rel)
            if now is None:
                p = os.path.join(self.root, rel)
                if os.path.lexists(p):  # only its letter case changed: what is there is new
                    self.made.add(_rel_in(self.root, p))
            elif self.after.setdefault(rel, _digest(now)) == self.was[rel]:
                safe_write.remove(self.root, copy)
                del self.rels[rel]
            elif _generated(rel, copy, now):
                own.add(rel)
        made = []
        for rel in sorted(self.made):
            p = os.path.join(self.root, rel)
            if os.path.isdir(p) and not os.path.islink(p) and any(r.startswith(rel + os.sep) for r in self.rels):
                made += [os.path.relpath(os.path.join(d, n), self.root) for d, _s, fs in os.walk(p) for n in fs]  # not the folder: a file of the user's was in it
            elif os.path.lexists(p):
                made.append(rel)
        made = [r for r in made if r not in self.rels or self._now(r) is None]
        if not self.undo:  # a list written anew after every added page is no one's text
            for rel in own:
                safe_write.remove(self.root, self.rels.pop(rel))
            own, made = set(), []
        if not set(self.rels) - own and all(_generated(r) for r in made):
            if self.folder:
                safe_write.rmtree(self.root, self.folder)
            self.folder, self.rels = None, {}
            return
        self._open()
        gone = [r for r in sorted(self.rels) if self._now(r) is None]
        for rel in gone:
            dest = os.path.join(self.folder, "deleted", rel)
            safe_write.makedirs(self.root, os.path.dirname(dest))
            safe_write.move(self.root, self.rels[rel], dest, as_is=True)
        self._manifest(gone, [r for r in sorted(self.rels) if r not in gone], made)
        for extra in ("made", "part"):
            if os.path.lexists(os.path.join(self.folder, extra)):
                safe_write.remove(self.root, os.path.join(self.folder, extra))
        audit.record(self.root, f"kb {self.operation}", "every file it changed, as it was", "allow", None, default_reason="no prompt (command ran as invoked)",
                     files=len(self.rels), batch=os.path.relpath(self.folder, self.root))


def _stopped(batch):
    """What an unfinished keep_copies folder holds: ({'deleted', 'modified', 'created'})."""
    def held(kind):
        top = os.path.join(batch, kind)
        return [os.path.relpath(os.path.join(d, n), top) for d, _dirs, files in os.walk(top) for n in files]
    out = {'deleted': held('deleted'), 'modified': held('modified'), 'created': []}
    try:
        with open(os.path.join(batch, 'made'), encoding='utf-8') as f:
            for line in f:
                rel = json.loads(line)
                if isinstance(rel, str) and rel not in out['modified'] and rel not in out['deleted']:
                    out['created'].append(rel)
    except (OSError, ValueError):
        pass  # the last line may be cut short
    return out


def _replace_all(kb_root, batch_name, drops, puts, after=None):
    """Delete `drops` [(rel, dest)] and write `puts` [(rel, src, dest)], but copy
    everything there now first (security review of 1.10.0: a week of notes in a
    page undo replaced was gone for good). Returns (ok, text): what to add to the
    message, or, when ok is False, why the vault is as it was."""
    # Never read a batch's file through a link: a batch from someone else can hold one.
    home = os.path.join(kb_root, TRASH_DIR)
    for rel, src, _dest in puts:
        if not inside(os.path.dirname(src), home, strict=True):
            return False, (f"Undo refused: the trash holds {rel} behind a link that leads elsewhere. Nothing was changed.")
    there, seen = [], set()
    for rel, dest in [(r, d) for r, d in drops] + [(r, d) for r, _s, d in puts]:
        if dest not in seen and os.path.lexists(dest):
            seen.add(dest)
            there.append((rel, dest))
    keep, kept = None, {}
    try:
        if there:
            keep = _keep_dir(kb_root, batch_name)
        for rel, dest in there:
            copy = os.path.join(keep, 'files', rel)
            same = next((kept[d] for _r, d in there if d in kept and _same_entry(d, dest)), None)
            if same:  # one file under two letter cases (a case-only rename on the Mac's disk)
                kept[dest] = same
                continue
            safe_write.makedirs(kb_root, os.path.dirname(copy))
            if os.path.lexists(copy):
                raise OSError(f"a copy of {rel} is already there")
            _copy_one(dest, copy)
            if _digest(copy) != _digest(dest):
                raise OSError(f"the copy of {rel} is not the same as the file")
            kept[dest] = copy
        if keep:
            _write_manifest(kb_root, os.path.join(keep, 'manifest.json'), {
                'operation': 'before-undo', 'undo_of': batch_name, 'files': [r for r, _d in there],
                'timestamp': time.strftime('%Y-%m-%d %H:%M:%S'), 'undone_at': time.strftime('%Y-%m-%d %H:%M:%S')})
    except (OSError, shutil.Error) as e:
        if keep:
            shutil.rmtree(keep, ignore_errors=True)  # vault-write-ok: the folder this undo just made
        return False, (f"Undo refused: it could not first keep a copy of what is there now ({e}). "
                       "Nothing was changed; the operation can still be undone.")

    # A file that is there now but not as the operation left it was edited since.
    edited = [rel for rel, dest in there
              if (after.get(rel, "") != _digest(dest) if isinstance(after, dict)
                  else not any(d == dest and _digest(s) == _digest(dest) for _r, s, d in puts))]
    touched = []
    try:
        for _rel, dest in drops:
            if not inside(os.path.dirname(dest), kb_root):
                raise safe_write.UnsafePath(dest, "its folder is outside the vault")
            touched.append(dest)
            _drop(kb_root, dest)
        for _rel, src, dest in puts:
            if not inside(os.path.dirname(dest), kb_root):
                raise safe_write.UnsafePath(dest, "its folder is outside the vault")
            touched.append(dest)
            _put_back(kb_root, src, dest)
    except (OSError, shutil.Error) as e:
        failed = []
        for dest in reversed(touched):
            try:
                _drop(kb_root, dest)
                if dest in kept:
                    _copy_one(kept[dest], dest)
            except (OSError, shutil.Error):
                failed.append(os.path.relpath(dest, kb_root))
        if failed:
            return False, (f"Undo failed half way ({e}), and these could not be put back: {', '.join(failed)}. "
                           f"Their contents are in {os.path.relpath(keep, kb_root) if keep else TRASH_DIR}/files/.")
        if keep:
            shutil.rmtree(keep, ignore_errors=True)  # vault-write-ok: the folder this undo just made
        return False, f"Undo failed ({e}). Everything was put back as it was, so nothing was changed."
    if not edited:
        return True, ""
    shown = ", ".join(edited[:10]) + (f" and {len(edited) - 10} more" if len(edited) > 10 else "")
    return True, (f"\nEdited since that operation, so undo kept a copy of what was there: {shown}"
                  f"\n  The copies are in {os.path.relpath(keep, kb_root)}/files/ (kept for 30 days).")


_OLD_REFRESH_RE = re.compile(r'^(\d{8}_\d{6})_refresh_wiki$')


def _older_refresh_note(trash_root, batch_name):
    """Up to 1.9.0, kb refresh-wiki left folders undo can't restore from (no manifest,
    no path). If one is newer than what was just undone, say so."""
    at = _batch_epoch(batch_name)
    newer = []
    for n in sorted(os.listdir(trash_root)):
        m = _OLD_REFRESH_RE.match(n)
        if not m:
            continue
        try:
            if at is None or time.mktime(time.strptime(m.group(1), '%Y%m%d_%H%M%S')) > at:
                newer.append(n)
        except (ValueError, OverflowError):
            newer.append(n)
    if not newer:
        return ""
    return (f"\nNote: {TRASH_DIR}/{newer[-1]}/ holds a page from before a newer `kb refresh-wiki` by an older "
            "Athena. Undo can't restore it: copy the page back by hand if you want it.")


def _set_aside(trash_root, batch, manifest):
    kb_root = os.path.dirname(trash_root)
    undone = os.path.join(trash_root, UNDONE_DIR)
    safe_write.makedirs(kb_root, undone)
    dest = os.path.join(undone, os.path.basename(batch))
    if os.path.exists(dest):
        safe_write.rmtree(kb_root, dest)
    safe_write.move(kb_root, batch, dest, as_is=True)
    manifest = dict(manifest or {}, undone_at=time.strftime('%Y-%m-%d %H:%M:%S'))
    try:
        _write_manifest(kb_root, os.path.join(dest, 'manifest.json'), manifest)
    except OSError:
        pass


def skip_last(kb_root, name, reason=None):
    """Set the newest batch aside without undoing it, so the ones before it can be. Its files stay
    in .undone/ until purge. Returns (ok, message)."""
    trash_root = os.path.join(kb_root, TRASH_DIR)
    batch = os.path.join(trash_root, name)
    if name not in [n for n, _p in _ordered_batches(trash_root)] or os.path.islink(batch):
        return False, f"{name} is not in the trash."
    bundle = _JS_BUNDLE_RE.match(name)
    manifest = _plugin_manifest(name, batch) if bundle else _read_manifest(os.path.join(batch, 'manifest.json'))
    try:
        _set_aside(trash_root, batch, dict(manifest or {}, skipped=True))
    except (OSError, shutil.Error) as e:
        return False, f"Could not pass over {name}: {e}. Nothing was changed."
    audit.record(kb_root, "kb undo", f"passed over {name}", "allow", reason, batch=os.path.join(TRASH_DIR, UNDONE_DIR, name))
    return True, f"Passed over: {name}. The vault is as it was; its files are in {TRASH_DIR}/{UNDONE_DIR}/{name}/ (kept for 30 days). Run kb undo for the operation before it."


def _restore_plugin_bundle(kb_root, bundle, reason):
    """Undo a plugin-shape bundle: every file goes back to the same
    vault-relative path, as the plugin's own undo did."""
    name = os.path.basename(bundle)
    conflicts, rels, done, puts, skipped = [], [], [], [], False
    for dirpath, _dirs, fnames in os.walk(bundle):
        for fn in fnames:
            src = os.path.join(dirpath, fn)
            rel = os.path.relpath(src, bundle)
            if not _validate_path(kb_root, rel):
                conflicts.append(f"{rel} (path escapes KB root — skipped)")
                skipped = True
                continue
            dest = os.path.join(kb_root, rel)
            if os.path.exists(dest):
                conflicts.append(f"{rel} (exists — overwritten)")
            puts.append((rel, src, dest))  # copied, the batch keeps its own as proof
            rels.append(rel)
            done.append(src)
    restored = len(puts)
    ok, told = _replace_all(kb_root, name, [], puts)
    if not ok:
        return False, told
    url_status.revive_removed(kb_root, only=rels)
    # (The old test, c.endswith("skipped"), never matched "...skipped)": every
    # bundle counted as complete and its skipped files were deleted.)
    if skipped:
        # Keep only what could not be restored, so the next undo neither
        # restores these files again over newer edits nor loses the rest.
        for src in done:
            try:
                safe_write.remove(kb_root, src)
            except OSError:
                pass
        msg = f"Restored {restored} files from {name}; left the rest in trash. The next `kb undo` meets it again: `kb undo --skip` passes over it"
    else:
        _set_aside(os.path.dirname(bundle), bundle, _plugin_manifest(os.path.basename(bundle), bundle))
        msg = f"Restored {restored} deleted + 0 modified files from: plugin {name}"
    if conflicts:
        msg += f"\nNotes: {'; '.join(conflicts)}"
    msg += told
    audit.record(kb_root, "kb undo", f"restored plugin bundle {name}", "allow", reason,
                 files=restored, batch=os.path.relpath(bundle, kb_root))
    return True, msg


def purge_old(kb_root, days=30):
    """Delete trash batches older than N days. Returns count purged."""
    purged = _purge_old(kb_root, days)
    audit.record(kb_root, "kb purge", f"{purged} batch(es) older than {days} days", "allow", None,
                 files=purged)
    return purged


def _purge_old(kb_root, days):
    trash_root = os.path.join(kb_root, TRASH_DIR)
    if not os.path.exists(trash_root) or not inside(trash_root, kb_root, strict=True):
        return 0  # no trash, or a link to a folder that isn't the vault's

    cutoff = time.time() - (days * 86400)
    purged = 0

    # Batches undo set aside (athena-29): aged by when they were undone. Fail
    # closed (automated security review): never through a symlink, never
    # outside the trash, only batch-named directories with a manifest that
    # says when they were undone; anything else is left alone.
    undone = os.path.join(trash_root, UNDONE_DIR)
    real_trash = os.path.realpath(trash_root)
    if (os.path.isdir(undone) and not os.path.islink(undone)
            and same_path(os.path.dirname(os.path.realpath(undone)), real_trash)):
        for name in sorted(os.listdir(undone)):
            batch = os.path.join(undone, name)
            if os.path.islink(batch) or not os.path.isdir(batch) or _batch_epoch(name) is None:
                continue
            try:
                with open(os.path.join(batch, 'manifest.json')) as f:
                    when = time.mktime(time.strptime(json.load(f)['undone_at'], '%Y-%m-%d %H:%M:%S'))
            except (OSError, ValueError, OverflowError, KeyError, TypeError, json.JSONDecodeError):
                continue  # can't tell its age: keep it
            if when < cutoff:
                safe_write.rmtree(kb_root, batch)
                purged += 1

    for batch in sorted(glob.glob(os.path.join(trash_root, '*'))):
        if not os.path.isdir(batch) or os.path.islink(batch):
            continue
        if _JS_BUNDLE_RE.match(os.path.basename(batch)):  # no manifest: aged by its name
            if _batch_epoch(os.path.basename(batch)) < cutoff:
                safe_write.rmtree(kb_root, batch)
                purged += 1
            continue
        manifest_path = os.path.join(batch, 'manifest.json')
        if os.path.exists(manifest_path):
            # Aged by the manifest's time, else by the folder's name. Neither: kept (its age is unknown).
            try:
                when = time.mktime(time.strptime((_read_manifest(manifest_path) or {}).get('timestamp', ''), '%Y-%m-%d %H:%M:%S'))
            except (ValueError, OverflowError, TypeError):
                when = _batch_epoch(os.path.basename(batch))
            if when is not None and when < cutoff:
                safe_write.rmtree(kb_root, batch)
                purged += 1
    return purged


def list_trash(kb_root):
    """List all trash batches. Returns list of (batch_name, manifest)."""
    trash_root = os.path.join(kb_root, TRASH_DIR)
    if not os.path.exists(trash_root):
        return []

    results = []
    for name, batch in _ordered_batches(trash_root):
        if _JS_BUNDLE_RE.match(name):
            results.append((name, _plugin_manifest(name, batch)))
            continue
        manifest_path = os.path.join(batch, 'manifest.json')
        if os.path.exists(manifest_path):
            results.append((os.path.basename(batch), _read_manifest(manifest_path) or {'error': 'corrupt manifest'}))
    return results
