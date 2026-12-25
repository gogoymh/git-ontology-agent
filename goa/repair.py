"""Opening a conversation whose files were damaged: a disk that filled up, a power cut, a half-written copy.

`check` runs every time a conversation is opened. It reads HEAD, the config, every branch and the latest commit of each,
which opening reads anyway, so a sound conversation pays next to nothing. Only when one of them cannot be read does
`heal` look at every file, with `goa.lock` held: each branch goes to its newest commit that reads in full, a commit in
the middle of the history that is gone is left out of it (`info/grafts`, as git knows it), and every damaged file is
moved to `damaged/` in the conversation folder. Nothing is deleted. The user is told once what was put back and which
requests are lost.

Only a conversation GOA made is touched (`ours`). In any other repository, such as the user's own that worktrees are
made from, nothing is moved."""
from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import subprocess
import time
import zlib
from typing import Any, Dict, Iterator, List, NamedTuple, Optional, Set, Tuple

from . import gitstore, i18n, log, packfile

_log = log.get("repair")

FOLDER = "damaged"           # in the conversation folder: where damaged files go
_NOTICE = "notice.json"      # what the user still has to be told
_BRANCH = re.compile(r"main|answers|(?:cancelled/)?req/\d+")
_HEX = re.compile(r"[0-9a-f]{40}")
_ZERO = "0" * 40
_WHO = b"<goa@localhost>"
_HEAD = "ref: refs/heads/main\n"


class Healed(NamedTuple):
    moved: List[str]        # files put aside, relative to the git folder
    when: int               # commit time of the state main holds now, 0 when it starts empty
    lost: List[int]         # numbers of the requests whose work is gone
    last: int               # the newest request main holds


def _gitdir(path: str) -> str:
    plain = os.path.join(path, ".git")
    if os.path.isdir(plain):
        return plain
    return path if os.path.isdir(os.path.join(path, "objects")) and os.path.isdir(os.path.join(path, "refs")) else ""


def _read(path: str) -> bytes:
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return b""


def _files(top: str) -> Iterator[Tuple[str, str]]:
    """(name with /, path) of every file under `top` that is no lock."""
    for folder, _, names in os.walk(top):
        for name in names:
            if not name.endswith(".lock"):
                full = os.path.join(folder, name)
                yield os.path.relpath(full, top).replace(os.sep, "/"), full


def _packed_refs(gitdir: str) -> Tuple[Dict[str, str], bool]:
    """The refs of packed-refs, and whether every line of it reads."""
    out: Dict[str, str] = {}
    raw = _read(os.path.join(gitdir, "packed-refs"))
    if not raw:
        return out, not os.path.exists(os.path.join(gitdir, "packed-refs"))
    good = raw.endswith(b"\n")
    for line in raw.decode("utf-8", "replace").splitlines():
        sha, _, name = line.partition(" ")
        if line.startswith("#") or line.startswith("^") and _HEX.fullmatch(line[1:]):
            continue
        if _HEX.fullmatch(sha) and name.startswith("refs/"):
            out[name] = sha
        else:
            good = False
    return out, good


def _reflog(gitdir: str, name: str) -> List[Tuple[str, str, bytes]]:
    """(old, new, the rest) of each move of a branch, oldest first; lines that do not read are left out."""
    out = []
    for line in _read(os.path.join(gitdir, "logs", "refs", "heads", *name.split("/"))).split(b"\n"):
        if re.match(rb"[0-9a-f]{40} [0-9a-f]{40} ", line):
            out.append((line[:40].decode(), line[41:81].decode(), line[82:]))
    return out


def _loose(path: str) -> Optional[Tuple[str, bytes]]:
    """(kind, data) of a loose object file whose content is what its name says."""
    try:
        with open(path, "rb") as f:
            raw = zlib.decompress(f.read())
    except (OSError, zlib.error):
        return None
    if hashlib.sha1(raw).hexdigest() != os.path.basename(os.path.dirname(path)) + os.path.basename(path):
        return None
    head, _, data = raw.partition(b"\0")
    return head.partition(b" ")[0].decode("ascii", "replace"), data


def _objects(gitdir: str) -> Iterator[Tuple[str, str]]:
    """(sha, path) of every loose object."""
    for name, full in _files(os.path.join(gitdir, "objects")):
        sha = name.replace("/", "")
        if len(name) == 41 and _HEX.fullmatch(sha):
            yield sha, full


def ours(gitdir: str) -> bool:
    """Whether GOA made this repository, told from what still reads: it has no branch but GOA's own, and its main began
    with GOA's first commit."""
    names = {n for n, _ in _files(os.path.join(gitdir, "refs", "heads"))} | {n for n, _ in _files(os.path.join(gitdir, "logs", "refs", "heads"))}
    others = [n for n in _packed_refs(gitdir)[0] if not n.startswith("refs/heads/")]
    names |= {n[len("refs/heads/"):] for n in _packed_refs(gitdir)[0] if n.startswith("refs/heads/")}
    others += [n for n, _ in _files(os.path.join(gitdir, "refs")) if not n.startswith("heads/")]
    if others or any(not _BRANCH.fullmatch(n) for n in names):
        return False
    first = next(iter(_reflog(gitdir, "main")), None)
    if first is not None:
        return first[0] == _ZERO and _WHO in first[2]
    subject = gitstore.FIRST_SUBJECT.encode()
    for _, full in _objects(gitdir):
        got = _loose(full)
        if got and got[0] == "commit" and b"\nparent " not in got[1].partition(b"\n\n")[0] and got[1].partition(b"\n\n")[2].startswith(subject):
            return True
    return False


# --- looking ---------------------------------------------------------------------------------------------------------------
def _good_config(gitdir: str) -> bool:
    raw = _read(os.path.join(gitdir, "config"))
    return b"\0" not in raw and b"[core]" in raw and raw.endswith(b"\n") and re.search(rb"(?m)^\s*bare\s*=\s*(?:true|false)\s*$", raw) is not None


def _good_head(gitdir: str) -> bool:
    raw = _read(os.path.join(gitdir, "HEAD")).strip()
    return re.fullmatch(rb"[0-9a-f]{40}|ref: refs/heads/(?:main|answers|(?:cancelled/)?req/\d+)", raw) is not None


def _good_index(gitdir: str) -> bool:
    path = os.path.join(gitdir, "index")
    if not os.path.exists(path):
        return True
    raw = _read(path)
    return raw[:4] == b"DIRC" and len(raw) >= 32 and (raw[-20:] == bytes(20) or hashlib.sha1(raw[:-20]).digest() == raw[-20:])


def _complete(repo: "gitstore.Repo", sha: str, merged: bool = False) -> bool:
    """Whether a commit, its tree and every file in it read. policy.yaml is the same in every commit and is written again
    with the next one, so no commit is given up for it. The files of a `merged` one are looked up and not read: opening
    reads none of them, a conversation has one such commit per request, and one that does not read is found when asked for."""
    try:
        tree = repo._commit_info(sha)[0]
        if merged and repo._has_packed(bytes.fromhex(tree)):
            return True
        kind, data = repo._object(tree)
        if kind != "tree":
            return False
        i = 0
        while i < len(data):
            nul = data.index(b"\0", i)
            if data[i:nul].partition(b" ")[2] != b"policy.yaml":
                repo._object(data[nul + 1:nul + 21].hex())
            i = nul + 21
        return True
    except (OSError, RuntimeError, ValueError):
        return False


def check(repo: "gitstore.Repo") -> str:
    """What is wrong with a conversation as it is opened, or "". Asked inside a `reading()` block: the commits it walks
    are the ones opening reads next, so they are read once."""
    gitdir = repo._gitdir
    if not gitdir:
        return ""
    if not _good_index(gitdir):
        return "the index does not read"
    if not _packed_refs(gitdir)[1]:
        return "packed-refs does not read"
    heads = repo._heads() or {}
    for name, sha in heads.items():
        if not _BRANCH.fullmatch(name):
            return ""  # not a conversation GOA made
        if not sha:
            return f"branch {name} does not read"
    if "main" not in heads and (heads or os.path.isdir(os.path.join(gitdir, "logs"))):
        return "main is gone"
    seen: Set[str] = set()
    for name, sha in sorted(heads.items(), key=lambda x: x[0] != "main"):  # what main holds is known before the others
        if name.startswith("cancelled/"):  # opening reads none of these; one that is asked for later is looked at then
            continue
        if not _complete(repo, str(sha), merged=sha in seen):
            return f"the latest commit of {name} does not read"
        stack = [str(sha)]
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            try:
                stack.extend(repo._commit_info(cur)[1])
            except (OSError, RuntimeError, ValueError):
                return f"commit {cur[:7]} of {name} does not read"
    return ""


# --- putting it back ----------------------------------------------------------------------------------------------------------
class _Aside:
    """Moves damaged files to `damaged/` in the conversation folder."""

    def __init__(self, path: str, gitdir: str):
        self.path, self.gitdir, self.moved = path, gitdir, []  # type: str, str, List[str]
        self.folder = os.path.join(path, FOLDER, time.strftime("%Y%m%d-%H%M%S"))

    def move(self, full: str) -> None:
        if not os.path.exists(full):
            return
        rel = os.path.relpath(full, self.gitdir)
        to = os.path.join(self.folder, rel)
        while os.path.exists(to):
            to += "_"
        os.makedirs(os.path.dirname(to), exist_ok=True)
        os.replace(full, to)
        self.moved.append(rel.replace(os.sep, "/"))
        _log.warning("moved damaged file %s to %s", rel, to)


def files(path: str) -> Optional[_Aside]:
    """HEAD and the config, written again when they do not read: git needs both before it reads anything. Run before the
    repository is opened."""
    gitdir = _gitdir(path)
    if not gitdir or _good_head(gitdir) and _good_config(gitdir) or not ours(gitdir):
        return None
    aside = _Aside(path, gitdir)
    if not _good_head(gitdir):
        aside.move(os.path.join(gitdir, "HEAD"))
        _write(os.path.join(gitdir, "HEAD"), _HEAD)
    if not _good_config(gitdir):
        aside.move(os.path.join(gitdir, "config"))
        bare = "true" if gitdir == path else "false"
        _write(os.path.join(gitdir, "config"),
               f"[core]\n\trepositoryformatversion = 0\n\tfilemode = {'false' if os.name == 'nt' else 'true'}\n\tbare = {bare}\n\tlogallrefupdates = true\n")
    return aside


def _write(path: str, text: str) -> None:
    tmp = f"{path}.new{os.getpid()}"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _git(path: str, *args: str, stdin: Any = subprocess.DEVNULL) -> Tuple[int, str]:
    try:
        res = subprocess.run(["git", "-C", path, *args], stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=gitstore.clean_env())
    except OSError:
        return 127, ""
    return res.returncode, res.stdout.decode("utf-8", "replace")


def _salvage(repo: "gitstore.Repo", folder: str, idx: str) -> int:
    """Write every object of a pack that still reads as a file of its own; how many did."""
    packs, n = packfile.Packs(folder, repo._loose), 0
    try:
        pack = next(p for p in packs._open() if p.name == os.path.basename(idx))
        shas = [bytes(pack.idx[pack._shas + i * 20:pack._shas + i * 20 + 20]).hex() for i in range(pack.count)]
        for sha in shas:
            try:
                got = packs.read(sha, rescan=False)
            except Exception:  # whatever a damaged entry makes of the reader: this object is gone
                continue
            if got:
                repo._write_object(*got)
                n += 1
    except (packfile.PackError, OSError, ValueError, StopIteration, struct.error) as e:
        _log.debug("%s cannot be read object by object: %s", idx, e)
    finally:
        packs.close()
    return n


def _mend_packs(aside: _Aside, repo: "gitstore.Repo") -> None:
    """An index that does not read is made again from its pack; from a damaged pack every object that still reads is
    taken out into a file of its own."""
    folder = os.path.join(aside.gitdir, "objects", "pack")
    names = sorted(n for n, _ in _files(folder) if "/" not in n)
    for idx in [n for n in names if n.endswith(".idx") and n[:-4] + ".pack" not in names]:
        aside.move(os.path.join(folder, idx))
    for name in [n for n in names if n.endswith(".pack")]:
        pack, idx = os.path.join(folder, name), os.path.join(folder, name[:-5] + ".idx")
        if os.path.exists(idx) and _git(aside.path, "verify-pack", idx)[0] == 0:
            continue
        saved = os.path.exists(idx) and _salvage(repo, folder, idx)
        aside.move(idx)
        for extra in (".rev", ".bitmap", ".mtimes"):
            aside.move(pack[:-5] + extra)
        if _git(aside.path, "index-pack", pack)[0] == 0:
            _log.info("made the index of %s again", name)
            continue
        aside.move(idx)
        aside.move(pack)
        if saved:
            _log.warning("%d object(s) of %s still read and are kept", saved, name)
            continue
        with open(os.path.join(aside.folder, os.path.relpath(pack, aside.gitdir)), "rb") as f:
            _git(aside.path, "unpack-objects", "-r", "-q", stdin=f)


def _mend_refs(aside: _Aside) -> Dict[str, str]:
    """Every branch with the commit its file names, "" for one whose file does not read or is gone."""
    gitdir = aside.gitdir
    packed, good = _packed_refs(gitdir)
    if not good:
        aside.move(os.path.join(gitdir, "packed-refs"))
        if packed:
            _write(os.path.join(gitdir, "packed-refs"), gitstore._PACKED_HEADER.decode() + "".join(f"{sha} {name}\n" for name, sha in sorted(packed.items())))
    heads = {n[len("refs/heads/"):]: sha for n, sha in packed.items() if n.startswith("refs/heads/")}
    for name, full in list(_files(os.path.join(gitdir, "refs", "heads"))):
        sha = _read(full).strip().decode("ascii", "replace")
        if not _HEX.fullmatch(sha):
            aside.move(full)
            sha = ""
        heads[name] = sha
    for name, _ in _files(os.path.join(gitdir, "logs", "refs", "heads")):  # a branch that is closed takes its log with it
        if _BRANCH.fullmatch(name):
            heads.setdefault(name, "")
    heads.setdefault("main", "")
    return heads


def _of(name: str, message: str) -> bool:
    """Whether a commit with this message was made on the branch `name`."""
    subject = message.partition("\n")[0]
    if name == "answers":
        return subject.startswith("answer(")
    if name == "main":
        return subject.startswith((gitstore.FIRST_SUBJECT, "Merge req/"))
    return re.search(rf"(?m)^Branch: req/{name.rpartition('/')[2]}$", message) is not None and not subject.startswith("Merge req/")


def heal(repo: "gitstore.Repo", why: str, aside: Optional[_Aside] = None) -> Optional[Healed]:
    """Put a damaged conversation back to the newest state that reads. Called with `goa.lock` held. None when GOA did not
    make the repository: then nothing is touched."""
    gitdir = repo._gitdir or _gitdir(repo.path)
    if not gitdir or not ours(gitdir):
        _log.warning("%s: %s; GOA did not make this repository, so it is left as it is", repo.path, why)
        return None
    _log.warning("%s is damaged (%s): putting it back to the newest state that reads", repo.path, why)
    aside = aside or _Aside(repo.path, gitdir)
    if not _good_index(gitdir):
        aside.move(os.path.join(gitdir, "index"))
    _mend_packs(aside, repo)
    for sha, full in list(_objects(gitdir)):
        if _loose(full) is None:
            aside.move(full)
    heads = _mend_refs(aside)
    repo.forget()
    before: Dict[str, str] = {}   # commit -> the one its branch was at before it, as the reflogs tell
    for name in heads:
        for old, new, _ in _reflog(gitdir, name):
            if old != _ZERO:
                before.setdefault(new, old)
    whole: Dict[str, bool] = {}

    def good(sha: str) -> bool:
        if sha not in whole:
            whole[sha] = _complete(repo, sha)
        return whole[sha]

    def back(sha: Optional[str]) -> str:
        """The nearest commit at or before `sha` that reads in full, or ""."""
        seen: Set[str] = set()
        while sha and sha not in seen:
            seen.add(sha)
            if good(sha):
                return sha
            try:
                parents = repo._commit_info(sha)[1]
            except (OSError, RuntimeError, ValueError):
                parents = ()
            sha = parents[0] if parents else before.get(sha)
        return ""

    every: List[str] = []

    def newest(name: str) -> str:
        """The newest commit of a branch by what the commits say, when neither its file nor its log tells."""
        if not every:
            every.extend(line.split()[0] for line in _git(repo.path, "cat-file", "--batch-all-objects", "--batch-check=%(objectname) %(objecttype)")[1].splitlines()
                         if line.endswith(" commit"))
        fit = [s for s in every if good(s) and _of(name, repo._commit_info(s)[3])]
        inner = {p for s in fit for p in repo._commit_info(s)[1]}
        return max((s for s in fit if s not in inner), key=lambda s: repo._commit_info(s)[2], default="")

    found: Dict[str, str] = {}
    lost: Set[int] = set()
    with repo.reading():
        for name, sha in heads.items():
            log_ = _reflog(gitdir, name)
            to = back(sha) if sha else ""
            for _, new, _ in reversed([] if to else log_):
                to = back(new)
                if to:
                    break
            if to and not _of(name, repo._commit_info(to)[3]):
                to = ""
            found[name] = to or newest(name)
        _graft(repo, gitdir, [s for s in found.values() if s], good, back)
        main = found.get("main", "")
        for name, to in list(found.items()):
            n = int(name.rpartition("/")[2]) if "req/" in name else 0
            if n and to and main and not name.startswith("cancelled/") and not repo._ancestors(to) & repo._ancestors(main):
                to = found[name] = ""  # nothing it was built on is left
            if n and not to:
                lost.add(n)
        for name, to in found.items():
            if to != heads[name]:
                _move(aside, name, to)
                _log.warning("%s goes from %s to %s", name, heads[name][:7] or "a file that does not read", to[:7] or "nothing")
    repo.forget()
    held = {name: [int(c.id[4:]) for c in repo.read_state(name) if re.fullmatch(r"req\.\d+", c.id)] for name, to in found.items() if to and name != "answers"}
    kept = held.get("main", [])
    if found.get("answers"):  # a request that was worked on, and that no branch knows of any more
        for _, body in repo.log("answers", n=1 << 30):
            if re.search(r"(?m)^Relation: k[123]\b", body):
                lost.update(int(x) for line in re.findall(r"(?m)^Request: (.*)$", body) for x in re.findall(r"req\.(\d+)", line))
    lost -= {n for ns in held.values() for n in ns}
    when = repo._commit_info(main)[2] if main else 0
    healed = Healed(aside.moved, when, sorted(lost), max(kept, default=0))
    _log.warning("%s: %d damaged file(s) put aside, main is at %s (request %d), lost request(s): %s", repo.path, len(aside.moved),
                 main[:7] or "a new start", healed.last, healed.lost or "none")
    return healed


def _move(aside: _Aside, name: str, to: str) -> None:
    path = os.path.join(aside.gitdir, "refs", "heads", *name.split("/"))
    if to:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        _write(path, to + "\n")
        return
    aside.move(path)
    aside.move(os.path.join(aside.gitdir, "logs", "refs", "heads", *name.split("/")))
    packed, _ = _packed_refs(aside.gitdir)
    if packed.pop(f"refs/heads/{name}", None):
        _write(os.path.join(aside.gitdir, "packed-refs"), gitstore._PACKED_HEADER.decode() + "".join(f"{s} {n}\n" for n, s in sorted(packed.items())))


def _graft(repo: "gitstore.Repo", gitdir: str, heads: List[str], good: Any, back: Any) -> None:
    """Leave the commits that do not read out of the history: their children go on from the nearest one that does."""
    lines: Dict[str, List[str]] = {}
    seen, stack = set(heads), list(heads)
    while stack:
        cur = stack.pop()
        parents = list(repo._commit_info(cur)[1])
        now = [p if good(p) else back(p) for p in parents]
        now = list(dict.fromkeys(p for p in now if p))
        if now != parents:
            lines[cur] = now
        for p in now:
            if p not in seen:
                seen.add(p)
                stack.append(p)
    if lines:
        old = {line.split()[0]: line.split()[1:] for line in _read(os.path.join(gitdir, "info", "grafts")).decode("ascii", "replace").splitlines() if line.strip()}
        os.makedirs(os.path.join(gitdir, "info"), exist_ok=True)
        _write(os.path.join(gitdir, "info", "grafts"), "".join(" ".join([sha, *ps]) + "\n" for sha, ps in {**old, **lines}.items()))
        repo.forget()
        _log.warning("%d commit(s) go on without a parent that does not read", len(lines))


# --- telling ---------------------------------------------------------------------------------------------------------------------
def remember(path: str, healed: Healed) -> None:
    """Keep what the user has to be told until an answer says it: the conversation may be closed before one is given."""
    os.makedirs(os.path.join(path, FOLDER), exist_ok=True)
    _write(os.path.join(path, FOLDER, _NOTICE), json.dumps(healed._asdict()))


def notice(path: str, lang: str) -> str:
    """What to tell the user about a repair not told yet, or ""."""
    file = os.path.join(path, FOLDER, _NOTICE)
    raw = _read(file)
    if not raw:
        return ""
    os.unlink(file)
    try:
        h = Healed(**json.loads(raw.decode("utf-8")))
    except (ValueError, TypeError):
        return ""
    ko = i18n.template_lang(lang) == "ko"
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(h.when)) if h.when else ""
    if ko:
        lost = f"잃은 요청은 {', '.join(i18n.ordinal(n, 'ko') for n in h.lost)} 요청입니다. 필요하면 다시 말씀해 주세요." if h.lost else "잃은 요청은 없습니다."
        to = f"{when}에 저장한 상태({i18n.ordinal(h.last, 'ko')} 요청까지)로" if h.last else "처음 상태로"
        return f"대화 파일 {len(h.moved)}개가 손상되어 {to} 복구했습니다. {lost} 손상된 파일은 대화 폴더의 {FOLDER}에 옮겨 두었습니다."
    lost = f"Lost: your {i18n.join([i18n.ordinal(n, 'en') for n in h.lost], 'en')} request. Please send it again if you need it." if h.lost else "No request was lost."
    to = f"the state saved at {when} (up to your {i18n.ordinal(h.last, 'en')} request)" if h.last else "an empty state"
    many = f"{len(h.moved)} files" if len(h.moved) != 1 else "One file"
    return f"{many} of this conversation {'were' if len(h.moved) != 1 else 'was'} damaged, so I put it back to {to}. {lost} The damaged files are in the {FOLDER} folder of the conversation."


def on_open(path: str) -> "gitstore.Repo":
    """The repository of a conversation, its HEAD and config written again first when git could not read them. Called with
    `goa.lock` held; the agent asks `check` about the rest in the block that reads it."""
    path = os.path.abspath(path)
    aside = files(path)
    repo = gitstore.Repo(path)
    if aside is not None:
        mend(repo, "HEAD or the config does not read", aside)
    return repo


def mend(repo: "gitstore.Repo", why: str, aside: Optional[_Aside] = None) -> bool:
    healed = heal(repo, why, aside)
    if healed is None:
        return False
    remember(repo.path, healed)
    return True
