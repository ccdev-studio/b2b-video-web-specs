# b2b-video-web-specs

Zero-dependency MIT Python CLI for calculating B2B web video bitrate budgets and auditing `+faststart`, `yuv420p`, and `bt709` FFmpeg commands. Built by [CCDEV Studio](https://ccdev.uk/).

```bash
python3 b2b_video_specs.py --preset saas_hero_16x9
python3 b2b_video_specs.py --self-test
python3 -m unittest discover -s tests -v
```

- Interactive Web Tool: https://ccdev-studio.github.io/
- Homepage Hero Engineering Guide: https://ccdev.uk/homepage-hero-video-saas-conversion/

## Notice
Independent Open-Source Notice: Passive security header checks, bitrate budgets, and encoding commands are for educational and engineering planning purposes only — not personalized tax, legal, financial, CPA, or formal security certification advice. All third-party product names and trademarks (including OWASP®, maintained by the OWASP Foundation, Inc.) belong to their respective owners with no affiliation or endorsement implied. Privacy Notice: These MIT-licensed CLI utilities run locally in your terminal or CI runner with zero analytics, zero tracking cookies, and zero third-party telemetry; `web_clearance_lite.py --url` sends only a direct passive HTTPS GET request to the single target URL you supply.
