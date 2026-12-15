#!/usr/bin/env python3
"""Patch DiscordBee to add a Last.fm-linked YouTube activity button.

Run by the repository's GitHub Actions workflow from the repository root.
This version locates the button section by its surrounding code markers rather
than requiring an exact whitespace-sensitive text block.
"""
from pathlib import Path
import re
import shutil

ROOT = Path.cwd()
MAIN = ROOT / "DiscordBee.cs"
PROJECT = ROOT / "DiscordBee.csproj"
HELPER = ROOT / "YouTubeLinkResolver.cs"

if not MAIN.is_file() or not PROJECT.is_file():
    raise SystemExit(
        "Run this script from the DiscordBee repository root "
        "(DiscordBee.cs and DiscordBee.csproj must be here)."
    )
if not HELPER.is_file():
    raise SystemExit("YouTubeLinkResolver.cs must be beside apply_patch.py.")

main_text = MAIN.read_text(encoding="utf-8-sig")
project_text = PROJECT.read_text(encoding="utf-8-sig")

if "StartYouTubeLookup(" in main_text or "YouTubeLinkResolver.cs" in project_text:
    raise SystemExit("This source tree already appears to contain the YouTube integration. No changes made.")

# 1) Add lookup state to the Plugin class.
field_anchor = "        private string _freeImageHostCachePath;\n"
if main_text.count(field_anchor) != 1:
    raise SystemExit("Could not uniquely locate the Plugin field insertion point in DiscordBee.cs.")
main_text = main_text.replace(
    field_anchor,
    field_anchor
    + "        private readonly object _youtubeLookupLock = new object();\n"
    + "        private string _youtubeLookupTrackKey;\n"
    + "        private string _youtubeLookupUrl;\n"
    + "        private volatile bool _isClosing;\n",
    1,
)

# 2) Mark the plugin as closing before disposing the Discord client.
# Match the known Close method while allowing indentation changes.
close_pattern = re.compile(
    r"(?m)^(?P<indent>[ \t]*)public void Close\(PluginCloseReason _\)\r?\n"
    r"(?P=indent)\{\r?\n"
    r"(?P<body_indent>[ \t]*)_discordClient\.Dispose\(\);\r?\n"
    r"(?P=indent)\}",
)
main_text, close_count = close_pattern.subn(
    lambda m: (
        f"{m.group('indent')}public void Close(PluginCloseReason _)\n"
        f"{m.group('indent')}{{\n"
        f"{m.group('body_indent')}_isClosing = true;\n"
        f"{m.group('body_indent')}_discordClient.Dispose();\n"
        f"{m.group('indent')}}}"
    ),
    main_text,
    count=1,
)
if close_count != 1:
    raise SystemExit("Could not uniquely locate Close(PluginCloseReason) in DiscordBee.cs.")

# 3) Insert the Last.fm lookup helpers before UpdateDiscordPresence.
update_anchor = "        private void UpdateDiscordPresence(PlayState playerGetPlayState)\n"
if main_text.count(update_anchor) != 1:
    raise SystemExit("Could not uniquely locate UpdateDiscordPresence in DiscordBee.cs.")
methods = r'''        private static string GetYouTubeLookupKey(Dictionary<string, string> metadata)
        {
            metadata.TryGetValue("Artist", out string artist);
            if (string.IsNullOrWhiteSpace(artist))
            {
                metadata.TryGetValue("AlbumArtist", out artist);
            }
            metadata.TryGetValue("TrackTitle", out string title);
            if (string.IsNullOrWhiteSpace(artist) || string.IsNullOrWhiteSpace(title))
            {
                return null;
            }
            return artist.Trim() + "\n" + title.Trim();
        }

        private void StartYouTubeLookup(Dictionary<string, string> metadata, PlayState playState)
        {
            if (playState != PlayState.Playing && playState != PlayState.Paused)
            {
                lock (_youtubeLookupLock)
                {
                    _youtubeLookupTrackKey = null;
                    _youtubeLookupUrl = null;
                }
                return;
            }
