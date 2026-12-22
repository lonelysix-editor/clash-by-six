"""Resolve only fork-owned assets and known branding fields in a pending merge."""

import html
import os
from pathlib import Path
import re
import subprocess
import tempfile


def git(*args):
    return subprocess.check_output(["git", *args])


APP = "android/app/src/main"
SCRIPT = ".github/scripts/sync-cocoon.py"
OWNED = [
    ".github/workflows",
    SCRIPT,
    ".github/README.md",
    "android/service/src/main/res/drawable/ic_service.xml",
    "assets/images/cocoon.png",
    "assets/images/icon.png",
    f"{APP}/ic_launcher-playstore.png",
    "test/android_tv_launcher_icon_test.dart",
    *[f":(glob){APP}/res/*/{name}" for name in (
        "ic_launcher*", "ic_banner.*", "cocoon_icon.*", "ic_shortcut_quick_settings_icon.*",
    )],
]

# Each expression matches only the branded value or declaration. Keep all
# other lines available for Git's normal three-way merge.
TITLE = r"(?m)^ +title: (?:app(?:Display)?Name|'[^'\n]*'),$"
RULES = {
    "lib/common/constant.dart": [
        r"(?m)^const appName = '[^'\n]*';(?:\nString get appDisplayName => Platform\.isAndroid \? '[^'\n]*' : appName;)?$",
    ],
    "lib/application.dart": [],
    "lib/common/app_localizations.dart": [
        r"developerAppTitle\((app(?:Display)?Name)\)",
        r"(?m)^ +: (app(?:Display)?Name);$",
    ],
    f"{APP}/res/values/colors.xml": [
        r'<color name="shortcut_background">[^<]*</color>',
    ],
    "lib/pages/error.dart": [TITLE],
    "lib/views/about.dart": [
        r"(?m)^ +app(?:Display)?Name,$",
        r"(?m)^ +(?:system\.isAndroid\n +\? 'assets/images/cocoon\.png'\n +: )?'assets/images/[^'\n]+\.png',$",
    ],
    "android/app/build.gradle.kts": [r'(?m)^ +applicationId = "[^"\n]+"$'],
    "android/common/src/main/res/values/strings.xml": [
        r'<string name="app_name">[^<]*</string>',
        r'<string name="service_channel_name">[^<]*</string>',
    ],
    "android/app/src/debug/AndroidManifest.xml": [r'android:label="[^"]+ Debug"'],
    f"{APP}/AndroidManifest.xml": [
        r'<application\b[^>]*?(android:icon="[^"]+")',
        r'<application\b[^>]*?(android:label="[^"]+")',
        r'<application\b[^>]*?(android:banner="[^"]+")',
        r'<service\b(?=[^>]*android:name="\.TileService")[^>]*?(android:icon="[^"]+")',
        r'<service\b(?=[^>]*android:name="\.TileService")[^>]*?(android:label="[^"]+")',
    ],
    **{f"{APP}/res/{folder}/styles.xml": [
        r'<item name="android:windowSplashScreenAnimatedIcon"[^>]*>[^<]*</item>',
        r'<item name="android:windowSplashScreenBackground"[^>]*>[^<]*</item>',
    ] for folder in ("values-v27", "values-night-v27")},
}


class Review(Exception):
    pass


def branded(path, original, other):
    for rule in RULES[path]:
        ours = re.findall(rule, original)
        theirs = re.findall(rule, other)
        if not ours or len(ours) != len(theirs):
            raise Review
        values = iter(ours)

        def replace(match):
            start, end = match.span(1 if match.groups() else 0)
            return other[match.start():start] + next(values) + other[end:match.end()]

        other = re.sub(rule, replace, other)
    return other


def resolve(path, conflicts):
    file = Path(path)
    if file.is_symlink() or not file.is_file():
        raise Review
    original = git("show", "HEAD:" + path).decode()
    if path in conflicts:
        stages = git("ls-files", "-u", "--", path).splitlines()
        if len(stages) != 3 or not all(row.startswith(b"100644 ") for row in stages):
            raise Review
        with tempfile.TemporaryDirectory() as tmp:
            files = [Path(tmp) / name for name in ("ours", "base", "incoming")]
            files[0].write_bytes(original.encode())
            for stage, target in ((1, files[1]), (3, files[2])):
                text = git("show", f":{stage}:{path}").decode()
                target.write_bytes(branded(path, original, text).encode())
            result = subprocess.run(["git", "merge-file", "-p", *files], stdout=subprocess.PIPE)
            if result.returncode:
                raise Review
            text = result.stdout.decode()
    else:
        text = file.read_bytes().decode()
    merged = branded(path, original, text)
    if path == "lib/common/constant.dart" and merged.count("String get appDisplayName") != 1:
        raise Review
    if path == "lib/application.dart" and "title: appTitle(" not in merged:
        raise Review
    if path in conflicts or merged != text:
        file.write_bytes(merged.encode())
        git("add", "--", path)


def main():
    git("rev-parse", "--verify", "MERGE_HEAD")
    # Restore cannot remove unmerged paths already deleted on our side.
    ours = set(git("ls-tree", "-r", "-z", "--name-only", "HEAD").split(b"\0"))
    incoming = set(git("ls-files", "-z", "--", *OWNED).split(b"\0"))
    extra = sorted(os.fsdecode(p) for p in incoming - ours if p)
    if extra:
        git("--literal-pathspecs", "rm", "-f", "--", *extra)
    git("restore", "--source=HEAD", "--staged", "--worktree", "--", *OWNED)
    git("rm", "-f", "--ignore-unmatch", "--", "README.md", "README_zh_CN.md")
    conflicts = set(git("diff", "--name-only", "--diff-filter=U", "-z").decode().split("\0")) - {""}
    review = conflicts - RULES.keys()
    changed = set(git("diff", "--cached", "--no-renames", "--name-only", "-z", "HEAD").decode().split("\0"))
    for path in RULES.keys() & (changed | conflicts):
        try:
            resolve(path, conflicts)
        except (Review, UnicodeError):
            review.add(path)
    if review:
        message = "Cocoon sync needs review. No changes were pushed."
        print("::error::" + message)
        report = ["## " + message, ""]
        for path in sorted(review):
            print("  " + repr(path))
            report.append("- <code>" + html.escape(repr(path)) + "</code>")
        if os.getenv("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
                print("\n".join(report), file=summary)
        raise SystemExit(1)
    git("write-tree")


if __name__ == "__main__":
    main()
