"""CLI entrypoint for Hikmah Archive 14-Platform Video Factory."""

from __future__ import annotations

import argparse
import os

from engine.pipeline import VideoFactoryPipeline


def main() -> None:
    parser = argparse.ArgumentParser(description="Hikmah Archive Automated Video Factory")
    parser.add_argument(
        "--mode",
        choices=["short", "medium", "deep_dive"],
        default=os.getenv("VIDEO_MODE", "short"),
    )
    parser.add_argument(
        "--region",
        choices=["all", "west", "asia"],
        default=os.getenv("REGION_FILTER", "all"),
    )
    parser.add_argument(
        "--platform",
        choices=["all", "youtube", "facebook"],
        default=os.getenv("TARGET_PLATFORM", "all"),
    )
    parser.add_argument(
        "--slot",
        choices=["", "short_1", "short_2", "long"],
        default=os.getenv("PUBLISH_SLOT", ""),
    )
    parser.add_argument(
        "--topic",
        default=os.getenv("CUSTOM_TOPIC", ""),
    )
    args = parser.parse_args()

    pipeline = VideoFactoryPipeline()
    pipeline.run(
        mode=args.mode,
        region=args.region,
        custom_topic=args.topic,
        target_platform=args.platform,
        slot=args.slot,
    )


if __name__ == "__main__":
    main()
