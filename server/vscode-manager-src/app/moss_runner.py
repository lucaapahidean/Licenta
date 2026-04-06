#!/usr/bin/env python3
"""
MOSS Runner — executes inside an ephemeral K8s Job.

Collects student submission source files from /submissions/<student>/,
sends them to Stanford's MOSS server, downloads the report, and emits
a JSON summary to stdout between delimiters (same pattern as evaluate_runner.py).

Usage:
    python3 moss_runner.py \
        --submissions /submissions \
        --output /output \
        --userid 41852407 \
        --language c \
        [--base-file /submissions/base/main.c] \
        [--ignore-limit 10] \
        [--num-matching 250] \
        [--directory-mode] \
        [--comment "Assignment 1 check"] \
        [--experimental]

Zero heavy dependencies — only mosspy + stdlib.
"""

import argparse
import json
import os
import sys
import time
import glob
import logging
from pathlib import Path

# Delimiters for extracting the JSON report from pod logs
RESULT_DELIM_START = "===MOSS_RESULT_START==="
RESULT_DELIM_END = "===MOSS_RESULT_END==="

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


def find_source_files(submissions_dir: Path, extensions: list[str]) -> dict[str, list[str]]:
    """
    Discover source files grouped by student.

    Expected layout:
        /submissions/<student_id>/file1.c
        /submissions/<student_id>/src/file2.c
        ...

    Returns: {student_id: [file_paths]}
    """
    students = {}
    for student_dir in sorted(submissions_dir.iterdir()):
        if not student_dir.is_dir():
            continue
        if student_dir.name == "base":
            continue  # skip base files directory

        files = []
        for ext in extensions:
            files.extend(
                str(p) for p in student_dir.rglob(f"*.{ext}")
                if p.is_file() and p.stat().st_size > 0
            )

        if files:
            students[student_dir.name] = sorted(files)

    return students


def get_extensions_for_language(language: str) -> list[str]:
    """Map MOSS language to file extensions."""
    mapping = {
        "c": ["c", "h"],
        "cc": ["cc", "cpp", "cxx", "hpp", "h", "hh"],
        "java": ["java"],
        "python": ["py"],
        "javascript": ["js", "jsx", "ts", "tsx"],
        "csharp": ["cs"],
        "ml": ["ml", "mli"],
        "pascal": ["pas", "pp"],
        "ada": ["adb", "ads"],
        "lisp": ["lisp", "lsp", "cl"],
        "scheme": ["scm", "ss"],
        "haskell": ["hs", "lhs"],
        "fortran": ["f", "f90", "f95"],
        "vhdl": ["vhd", "vhdl"],
        "verilog": ["v", "sv"],
        "perl": ["pl", "pm"],
        "matlab": ["m"],
        "mips": ["s", "asm"],
        "prolog": ["pl", "pro"],
        "vb": ["vb", "bas"],
        "modula2": ["mod", "def"],
        "a8086": ["asm", "s"],
        "plsql": ["sql", "pls", "plb"],
        "ascii": ["txt"],
    }
    return mapping.get(language, ["*"])


def parse_moss_html_report(report_dir: str) -> list[dict]:
    """
    Parse the downloaded MOSS HTML report to extract match data.
    Returns a list of match pairs with similarity percentages.
    """
    index_path = os.path.join(report_dir, "index.html")
    if not os.path.exists(index_path):
        return []

    matches = []
    try:
        with open(index_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()

        # Simple regex-based parsing (avoid heavy BS4 dependency in runner)
        import re

        # Find table rows with match data
        # Pattern: <a href="matchN.html">file1 (XX%)</a> ... <a href="matchN.html">file2 (YY%)</a> ... <td>lines</td>
        row_pattern = re.compile(
            r'<a href="(match\d+\.html)">\s*([^<]+?)\s*\((\d+)%\)\s*</a>'
            r'.*?'
            r'<a href="match\d+\.html">\s*([^<]+?)\s*\((\d+)%\)\s*</a>'
            r'.*?<td[^>]*>\s*(\d+)\s*</td>',
            re.DOTALL,
        )

        for m in row_pattern.finditer(content):
            matches.append({
                "match_file": m.group(1),
                "file1": m.group(2).strip(),
                "file1_percent": int(m.group(3)),
                "file2": m.group(4).strip(),
                "file2_percent": int(m.group(5)),
                "lines_matched": int(m.group(6)),
            })

    except Exception as e:
        logger.warning(f"Failed to parse MOSS report: {e}")

    return matches


def run_moss(args) -> dict:
    """Execute the MOSS check and return a structured report."""
    try:
        import mosspy
    except ImportError:
        return {
            "success": False,
            "error": "mosspy not installed. Install with: pip install mosspy",
        }

    submissions_dir = Path(args.submissions)
    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    language = args.language
    extensions = get_extensions_for_language(language)

    logger.info(f"MOSS Runner v1.0")
    logger.info(f"User ID   : {args.userid}")
    logger.info(f"Language  : {language}")
    logger.info(f"Extensions: {extensions}")
    logger.info(f"Submissions: {submissions_dir}")

    # Discover student files
    students = find_source_files(submissions_dir, extensions)
    if len(students) < 2:
        return {
            "success": False,
            "error": f"Need at least 2 students with source files, found {len(students)}",
            "students_found": list(students.keys()),
        }

    total_files = sum(len(fs) for fs in students.values())
    logger.info(f"Found {len(students)} students with {total_files} total files")

    # Initialize MOSS client
    m = mosspy.Moss(args.userid, language)

    # Apply configuration
    m.setIgnoreLimit(args.ignore_limit)
    if args.comment:
        m.setCommentString(args.comment)
    if args.num_matching:
        m.setNumberOfMatchingFiles(args.num_matching)
    if args.directory_mode:
        m.setDirectoryMode(1)
    if args.experimental:
        m.setExperimentalServer(1)

    # Add base files (starter code to ignore)
    base_dir = submissions_dir / "base"
    if base_dir.exists():
        for ext in extensions:
            for base_file in base_dir.rglob(f"*.{ext}"):
                if base_file.is_file() and base_file.stat().st_size > 0:
                    logger.info(f"Adding base file: {base_file}")
                    try:
                        m.addBaseFile(str(base_file))
                    except Exception as e:
                        logger.warning(f"Failed to add base file {base_file}: {e}")

    # Also add explicitly specified base files
    if args.base_files:
        for bf in args.base_files:
            if os.path.isfile(bf) and os.path.getsize(bf) > 0:
                logger.info(f"Adding base file (explicit): {bf}")
                try:
                    m.addBaseFile(bf)
                except Exception as e:
                    logger.warning(f"Failed to add base file {bf}: {e}")

    # Add student files with display names that include the student ID
    file_count = 0
    for student_id, files in students.items():
        for file_path in files:
            rel = os.path.relpath(file_path, str(submissions_dir))
            display = rel  # e.g. "student-abc/src/main.c"
            try:
                m.addFile(file_path, display)
                file_count += 1
            except Exception as e:
                logger.warning(f"Failed to add file {file_path}: {e}")

    logger.info(f"Added {file_count} files from {len(students)} students")
    logger.info("Sending to MOSS server...")

    # Send to MOSS
    try:
        url = m.send(
            lambda fp, dn: logger.info(f"  Uploaded: {dn}")
        )
    except Exception as e:
        return {
            "success": False,
            "error": f"MOSS server error: {e}",
            "students_checked": len(students),
            "files_sent": file_count,
        }

    if not url or len(url.strip()) == 0:
        return {
            "success": False,
            "error": "MOSS returned empty URL",
            "students_checked": len(students),
            "files_sent": file_count,
        }

    logger.info(f"MOSS Report URL: {url}")

    # Download the report
    report_dir = str(output_dir / "report")
    os.makedirs(report_dir, exist_ok=True)

    logger.info("Downloading report...")
    try:
        mosspy.download_report(
            url, report_dir, connections=8, log_level=logging.WARNING,
        )
    except Exception as e:
        logger.warning(f"Failed to download full report: {e}")
        # Still try to save the main page
        try:
            m.saveWebPage(url, os.path.join(report_dir, "index.html"))
        except Exception:
            pass

    # Parse the report
    matches = parse_moss_html_report(report_dir)

    logger.info(f"Found {len(matches)} similarity matches")

    # Build the result
    report = {
        "success": True,
        "url": url,
        "students_checked": len(students),
        "files_sent": file_count,
        "language": language,
        "matches": matches,
        "match_count": len(matches),
        "config": {
            "ignore_limit": args.ignore_limit,
            "directory_mode": args.directory_mode,
            "num_matching": args.num_matching,
            "comment": args.comment or "",
        },
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }

    # Save report JSON
    with open(output_dir / "moss_report.json", "w") as f:
        json.dump(report, f, indent=2)

    return report


def main():
    parser = argparse.ArgumentParser(description="MOSS Plagiarism Check Runner")
    parser.add_argument("--submissions", required=True, help="Dir with student submissions")
    parser.add_argument("--output", required=True, help="Dir for output report")
    parser.add_argument("--userid", required=True, type=int, help="MOSS user ID")
    parser.add_argument("--language", required=True, help="Programming language")
    parser.add_argument("--base-files", nargs="*", default=[], help="Base files to ignore")
    parser.add_argument("--ignore-limit", type=int, default=10,
                        help="Max times a passage may appear before ignored (MOSS -m)")
    parser.add_argument("--num-matching", type=int, default=250,
                        help="Max number of matching file pairs to show (MOSS -n)")
    parser.add_argument("--directory-mode", action="store_true",
                        help="Treat each directory as a single submission (MOSS -d)")
    parser.add_argument("--comment", type=str, default="",
                        help="Comment string for the MOSS submission (MOSS -c)")
    parser.add_argument("--experimental", action="store_true",
                        help="Use MOSS experimental server (MOSS -x)")
    args = parser.parse_args()

    report = run_moss(args)

    # Print summary
    print(f"\n{'=' * 60}")
    if report["success"]:
        print(f"  MOSS CHECK COMPLETE")
        print(f"  Students : {report['students_checked']}")
        print(f"  Files    : {report['files_sent']}")
        print(f"  Matches  : {report['match_count']}")
        print(f"  URL      : {report['url']}")
    else:
        print(f"  MOSS CHECK FAILED: {report['error']}")
    print(f"{'=' * 60}")

    # Emit structured report between delimiters
    print(f"\n{RESULT_DELIM_START}")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    print(RESULT_DELIM_END)

    sys.exit(0 if report["success"] else 1)


if __name__ == "__main__":
    main()
