"""CLI entry point for the university ETL pipeline."""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

from src.pipeline import UniversityETLPipeline, save_result

UNIVERSITIES = {
    "bucknell": "https://www.bucknell.edu/",
    "udc": "https://www.udc.edu/",
    "salisbury": "https://www.salisbury.edu/",
}

HEURISTIC_OUTPUT_DIR = Path("output")
LLM_OUTPUT_DIR = Path("output2")


def resolve_output_dir(pipeline: UniversityETLPipeline) -> Path:
    return LLM_OUTPUT_DIR if pipeline.use_llm else HEURISTIC_OUTPUT_DIR


def configure_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Extract structured university data from a domain."
    )
    parser.add_argument(
        "domain",
        nargs="?",
        help="University homepage URL (e.g. https://www.bucknell.edu/)",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        help="Output JSON file path",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Process all provided benchmark universities",
    )
    parser.add_argument(
        "--heuristic-only",
        action="store_true",
        help="Skip LLM and use rule-based extraction",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable debug logging",
    )
    return parser.parse_args()


def main() -> int:
    load_dotenv()
    args = parse_args()
    configure_logging(args.verbose)
    logger = logging.getLogger(__name__)

    if args.all:
        pipeline = UniversityETLPipeline(use_llm=False if args.heuristic_only else None)
        output_dir = resolve_output_dir(pipeline)
        logger.info("Writing results to %s", output_dir)
        for index, (slug, domain) in enumerate(UNIVERSITIES.items()):
            if index > 0 and pipeline.use_llm:
                logger.info("Waiting 40s before next Gemini request to avoid rate limits")
                time.sleep(40)
            result = pipeline.run(domain)
            save_result(result, output_dir / f"{slug}.json")
        return 0

    if not args.domain:
        print("Provide a domain URL or use --all.", file=sys.stderr)
        return 1

    pipeline = UniversityETLPipeline(use_llm=False if args.heuristic_only else None)
    result = pipeline.run(args.domain)
    output_path = args.output or resolve_output_dir(pipeline) / "result.json"
    save_result(result, output_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
