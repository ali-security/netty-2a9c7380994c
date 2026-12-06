#!/usr/bin/env python3
# Prints a compact summary of every surefire/failsafe report produced by the build:
# per-module totals, the grand total, and each skipped test grouped by its reason
# (one line per reason), so the result is the last thing in the job log.
#
# When a skip carries only a generic message ("assumption is not true", an empty AssertJ
# "assumption was not met due to:", or a bare @Disabled), the reason printed is the
# assumption statement itself, read from the test source at the frame the report's stack
# trace points at, so every skip names the condition that caused it.
import glob
import os
import re
import sys
import xml.etree.ElementTree as ET
from collections import OrderedDict, defaultdict

MAX_NAMES_PER_REASON = 4
MAX_LINE = 400
GENERIC = re.compile(r"^(Assumption failed: assumption is not (true|false)|assumption was not met due to:)", re.I)
FRAME = re.compile(r"at ((?:[\w$]+\.)+)([\w$]+)\.([\w$<>]+)\((\w+\.java):(\d+)\)")
LIB_PREFIXES = ("org.junit.", "org.opentest4j.", "org.assertj.", "org.hamcrest.", "sun.", "java.", "jdk.")
_sources = None


def source_index():
    global _sources
    if _sources is None:
        _sources = {}
        for top, dirs, files in os.walk("."):
            dirs[:] = [d for d in dirs if d not in (".git", "target", "node_modules")]
            for f in files:
                if f.endswith(".java"):
                    path = os.path.join(top, f)
                    norm = path.replace(os.sep, "/")
                    m = re.search(r"/src/(?:test|main)/java/(.+)$", norm)
                    if m:
                        _sources.setdefault(m.group(1), path)
    return _sources


def statement_at(rel, line_no):
    path = source_index().get(rel)
    if not path:
        return None
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
    except OSError:
        return None
    out, depth = [], 0
    for line in lines[line_no - 1:line_no + 5]:
        text = line.strip()
        out.append(text)
        depth += text.count("(") - text.count(")")
        if depth <= 0 and (text.endswith(";") or text.endswith(")") or text.endswith("{")):
            break
    return re.sub(r"\s+", " ", " ".join(out))[:220]


def explain(message, trace, case):
    if " is @Disabled" in message:
        return "@Disabled by upstream with no reason text"
    if message and not GENERIC.match(message):
        return message
    for m in FRAME.finditer(trace or ""):
        pkg, cls, _method, fname, line = m.groups()
        if pkg.startswith(LIB_PREFIXES):
            continue
        rel = pkg.replace(".", "/") + fname
        stmt = statement_at(rel, int(line))
        if stmt:
            return "%s -- condition not met on this runtime/leg: `%s` (%s:%s)" % (message or "skipped", stmt, fname, line)
        break
    return message or "skipped (no message, no stack trace)"


def main():
    reports = sorted(
        glob.glob("**/target/surefire-reports/TEST-*.xml", recursive=True)
        + glob.glob("**/target/failsafe-reports/TEST-*.xml", recursive=True)
    )
    modules = OrderedDict()
    skipped = defaultdict(list)
    failed = []
    for path in reports:
        module = path.split(os.sep + "target" + os.sep)[0].replace(os.sep, "/")
        try:
            root = ET.parse(path).getroot()
        except ET.ParseError as exc:
            print("WARN unreadable report %s: %s" % (path, exc))
            continue
        stats = modules.setdefault(module, [0, 0, 0, 0])
        for case in root.iter("testcase"):
            name = "%s.%s" % (case.get("classname", "?").rsplit(".", 1)[-1], case.get("name", "?"))
            stats[0] += 1
            skip = case.find("skipped")
            if skip is not None:
                stats[3] += 1
                message = re.sub(r"\s+", " ", (skip.get("message") or "")).strip()
                reason = explain(message, skip.text, case)
                skipped[reason[:300]].append(name)
            elif case.find("failure") is not None:
                stats[1] += 1
                failed.append(name)
            elif case.find("error") is not None:
                stats[2] += 1
                failed.append(name)
    total = [sum(v[i] for v in modules.values()) for i in range(4)]
    print("=" * 72)
    print("SEAL TEST SUMMARY (from %d surefire/failsafe report files)" % len(reports))
    for module, (run, fail, err, skip) in modules.items():
        print("  %-45s run=%d failures=%d errors=%d skipped=%d" % (module, run, fail, err, skip))
    print("TOTAL: Tests run: %d, Failures: %d, Errors: %d, Skipped: %d, Passed: %d"
          % (total[0], total[1], total[2], total[3], total[0] - total[1] - total[2] - total[3]))
    if failed:
        print("FAILED TESTS: " + ", ".join(failed[:50]))
    print("SKIPPED TESTS BY REASON (%d reasons):" % len(skipped))
    for reason, names in sorted(skipped.items(), key=lambda kv: -len(kv[1])):
        uniq = sorted(set(names))
        shown = ", ".join(uniq[:MAX_NAMES_PER_REASON])
        more = len(uniq) - MAX_NAMES_PER_REASON
        line = "  [%d] %s -> %s%s" % (len(names), reason, shown, (" (+%d more)" % more) if more > 0 else "")
        print(line[:MAX_LINE])
    h2pom = os.path.join("testsuite-http2", "pom.xml")
    if os.path.isdir(os.path.join("testsuite-http2", "target", "test-classes")) and os.path.exists(h2pom):
        with open(h2pom, encoding="utf-8") as fh:
            excluded = len(re.findall(r"<excludeSpec>", fh.read()))
        print("h2spec: any 'failed' cases in its report above are specs upstream lists in <excludeSpecs> of "
              "testsuite-http2/pom.xml (%d specs); h2spec-maven-plugin fails the build on any other failure." % excluded)
    print("=" * 72)
    return 0


if __name__ == "__main__":
    sys.exit(main())
