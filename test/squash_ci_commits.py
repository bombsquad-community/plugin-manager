"""Replace a PR branch's automatic CI commits with a single one.

Run from the root of a checkout of the PR's head, with the base branch
fetched:

    python squash_ci_commits.py <base ref>

Every "[ci] ..." commit by github-actions[bot] is dropped, and one
"[ci] apply-version-metadata" commit is added on top that stamps the
PR's versions afresh. The PR's content doesn't change: each remaining
commit keeps its exact snapshot and only loses the CI commits from its
ancestry, so nothing is re-applied, merged or conflict-resolved. Only
the generated manifests' stamps (commit_sha, released_on) differ from
the head they were made from.

Stamps name the commit whose files they checksum, so they point at the
last remaining commit, which therefore has to hold the final plugin
files. Formatting that the CI commits after it applied is folded into
it for that reason.

Prints the new head's sha, or the old one when there was nothing to do.
Fails without changing any ref if the result differs from the old head
in anything but stamps. Never imports or runs anything from the checkout:
auto_apply_version_metadata is imported from this script's own directory.
"""

import json
import os
import subprocess
import sys
import tempfile

from auto_apply_version_metadata import auto_apply_version_metadata

BOT_NAME = "github-actions[bot]"
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"
CI_SUBJECT_PREFIX = "[ci] "
CI_SUBJECT = "[ci] apply-version-metadata"

# The generated manifests, the only files a CI commit here may change.
MANIFESTS = (
    "index.json",
    "plugins/maps.json",
    "plugins/minigames.json",
    "plugins/utilities.json",
)
# The fields a fresh stamp may legitimately change.
STAMP_FIELDS = ("commit_sha", "released_on")


def git(*args, env=None):
    return subprocess.run(
        ("git",) + args,
        check=True,
        capture_output=True,
        text=True,
        env=None if env is None else {**os.environ, **env},
    ).stdout.strip()


def file_at(commit, path):
    """`path`'s contents at `commit`, or None if it isn't there."""
    try:
        return git("show", f"{commit}:{path}")
    except subprocess.CalledProcessError:
        return None


def is_ci_commit(sha, parents):
    if len(parents) != 1:
        return False
    email, subject = git("show", "-s", "--format=%ae%x00%s", sha).split("\0", 1)
    return email == BOT_EMAIL and subject.startswith(CI_SUBJECT_PREFIX)


def recommit(sha, tree, parents):
    """`sha` again with `tree` and `parents`, keeping its author, committer,
    dates and message.
    """
    fields = git("show", "-s", "--format=%an%x00%ae%x00%ad%x00%cn%x00%ce%x00%cd",
                 "--date=raw", sha).split("\0")
    env = dict(zip(
        ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_AUTHOR_DATE",
         "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "GIT_COMMITTER_DATE"),
        fields,
    ))
    raw = git("cat-file", "commit", sha)
    message = raw.split("\n\n", 1)[1] if "\n\n" in raw else ""
    args = ["commit-tree", tree]
    for parent in parents:
        args += ["-p", parent]
    return subprocess.run(
        ("git",) + tuple(args),
        check=True, capture_output=True, text=True, input=message,
        env={**os.environ, **env},
    ).stdout.strip()


def tree_with_manifests_from(tree_commit, manifests_commit):
    """`tree_commit`'s tree, with the manifests as `manifests_commit` has them."""
    with tempfile.TemporaryDirectory() as tmp:
        env = {"GIT_INDEX_FILE": os.path.join(tmp, "index")}
        git("read-tree", tree_commit, env=env)
        for path in MANIFESTS:
            entry = git("ls-tree", manifests_commit, "--", path)
            if entry:
                mode_type_sha = entry.split("\t", 1)[0].split()
                git("update-index", "--add", "--cacheinfo",
                    f"{mode_type_sha[0]},{mode_type_sha[2]},{path}", env=env)
            else:
                git("update-index", "--force-remove", "--", path, env=env)
        return git("write-tree", env=env)


def version_tables(path, manifest):
    """Each versions table in a manifest, keyed by plugin (None for index.json)."""
    if path == "index.json":
        return {None: manifest["versions"]}
    return {name: plugin["versions"] for name, plugin in manifest["plugins"].items()}


def unstamp(path, head_text, base_text):
    """The manifest as `head_text` has it, with every version the base branch
    doesn't have exactly like that set back to null, to be stamped afresh.
    """
    manifest = json.loads(head_text)
    base = json.loads(base_text) if base_text is not None else None
    base_tables = version_tables(path, base) if base is not None else {}
    for key, versions in version_tables(path, manifest).items():
        published = base_tables.get(key, {})
        for version, entry in versions.items():
            if entry is not None and published.get(version) != entry:
                versions[version] = None
    return manifest


def check_only_stamps_changed(path, old_text, new_text):
    """Fail unless the new manifest differs from the old only in stamps.

    A version the old one hadn't stamped yet (null) may be stamped now.
    """
    old, new = json.loads(old_text), json.loads(new_text)
    old_tables = version_tables(path, old)

    def without_stamps(manifest, unstamped_in_old=False):
        for key, versions in version_tables(path, manifest).items():
            for version, entry in versions.items():
                if unstamped_in_old and old_tables.get(key, {}).get(version, 0) is None:
                    versions[version] = None
                elif entry is not None:
                    for field in STAMP_FIELDS:
                        entry.pop(field, None)
        return manifest

    if without_stamps(new, unstamped_in_old=True) != without_stamps(old):
        sys.exit(f"{path}: re-stamping changed more than {', '.join(STAMP_FIELDS)}; "
                 "refusing. Was the branch's metadata up to date?")


def main():
    base_ref = sys.argv[1]
    head = git("rev-parse", "HEAD")
    base = git("merge-base", "HEAD", base_ref)

    rows = git("rev-list", "--reverse", "--topo-order", "--parents", f"{base}..{head}")
    commits = [(line.split()[0], line.split()[1:]) for line in rows.splitlines()]
    ci_commits = [sha for sha, parents in commits if is_ci_commit(sha, parents)]
    if not ci_commits or ci_commits == [head]:
        print("Nothing to squash.", file=sys.stderr)
        print(head)
        return

    # Rebuild the history without the CI commits. A commit none of whose
    # parents changed keeps its sha.
    rewritten = {}
    for sha, parents in commits:
        new_parents = list(dict.fromkeys(rewritten.get(p, p) for p in parents))
        if sha in ci_commits:
            rewritten[sha] = new_parents[0]
        elif new_parents == parents:
            rewritten[sha] = sha
        else:
            rewritten[sha] = recommit(sha, git("rev-parse", f"{sha}^{{tree}}"), new_parents)
    tip = rewritten[head]
    if tip == base:
        sys.exit("The branch has nothing but CI commits; refusing.")

    # The last commit gets the head's files, bar the manifests, so the
    # stamps can point at it.
    tree = tree_with_manifests_from(head, tip)
    if tree != git("rev-parse", f"{tip}^{{tree}}"):
        tip = recommit(tip, tree, git("show", "-s", "--format=%P", tip).split())

    # Stamp the PR's versions afresh, against the new last commit.
    git("checkout", "--quiet", "--detach", tip)
    for path in MANIFESTS:
        head_text = file_at(head, path)
        if head_text is None:
            continue
        manifest = unstamp(path, head_text, file_at(base, path))
        with open(path, "w") as fout:
            json.dump(manifest, fout, indent=2, ensure_ascii=False)
    auto_apply_version_metadata(tip)
    git("add", "--", *(path for path in MANIFESTS if os.path.exists(path)))
    if git("diff", "--cached", "--name-only"):
        bot = {"GIT_AUTHOR_NAME": BOT_NAME, "GIT_AUTHOR_EMAIL": BOT_EMAIL,
               "GIT_COMMITTER_NAME": BOT_NAME, "GIT_COMMITTER_EMAIL": BOT_EMAIL}
        git("commit", "--quiet", "--no-verify", "-m", CI_SUBJECT, env=bot)
    new_head = git("rev-parse", "HEAD")

    # The result has to be the old head, re-stamped.
    for path in git("diff", "--name-only", head, new_head).splitlines():
        if path not in MANIFESTS:
            sys.exit(f"{path} differs from the old head; refusing.")
        check_only_stamps_changed(path, file_at(head, path), file_at(new_head, path))
    print(new_head)


if __name__ == "__main__":
    main()
