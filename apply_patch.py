#!/usr/bin/env python3
# Adds a Last.fm track-page YouTube link as DiscordBee's second Rich Presence button.
# Run from the repository root in GitHub Actions.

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
    raise SystemExit("The YouTube integration already appears to be applied. No changes made.")

# Add lookup state to Plugin.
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

# Mark the plugin as closing before disposing the Discord client.
close_pattern = re.compile(
    r"(?m)^(?P<indent>[ \t]*)public void Close\(PluginCloseReason _\)\r?\n"
    r"(?P=indent)\{\r?\n"
    r"(?P<body_indent>[ \t]*)_discordClient\.Dispose\(\);\r?\n"
    r"(?P=indent)\}"
)
main_text, close_count = close_pattern.subn(
    lambda match: (
        f"{match.group('indent')}public void Close(PluginCloseReason _)\n"
        f"{match.group('indent')}{{\n"
        f"{match.group('body_indent')}_isClosing = true;\n"
        f"{match.group('body_indent')}_discordClient.Dispose();\n"
        f"{match.group('indent')}}}"
    ),
    main_text,
    count=1,
)
if close_count != 1:
    raise SystemExit("Could not uniquely locate Close(PluginCloseReason) in DiscordBee.cs.")

# Insert Last.fm lookup methods before UpdateDiscordPresence. Build the C# block
# from individual strings so the Python file has no multiline quote delimiters.
update_anchor = "        private void UpdateDiscordPresence(PlayState playerGetPlayState)\n"
if main_text.count(update_anchor) != 1:
    raise SystemExit("Could not uniquely locate UpdateDiscordPresence in DiscordBee.cs.")
method_lines = [
    "        private static string GetYouTubeLookupKey(Dictionary<string, string> metadata)",
    "        {",
    '            metadata.TryGetValue("Artist", out string artist);',
    "            if (string.IsNullOrWhiteSpace(artist))",
    "            {",
    '                metadata.TryGetValue("AlbumArtist", out artist);',
    "            }",
    '            metadata.TryGetValue("TrackTitle", out string title);',
    "            if (string.IsNullOrWhiteSpace(artist) || string.IsNullOrWhiteSpace(title))",
    "            {",
    "                return null;",
    "            }",
    '            return artist.Trim() + "\\n" + title.Trim();',
    "        }",
    "",
    "        private void StartYouTubeLookup(Dictionary<string, string> metadata, PlayState playState)",
    "        {",
    "            if (playState != PlayState.Playing && playState != PlayState.Paused)",
    "            {",
    "                lock (_youtubeLookupLock)",
    "                {",
    "                    _youtubeLookupTrackKey = null;",
    "                    _youtubeLookupUrl = null;",
    "                }",
    "                return;",
    "            }",
    "            string key = GetYouTubeLookupKey(metadata);",
    "            if (string.IsNullOrWhiteSpace(key))",
    "            {",
    "                lock (_youtubeLookupLock)",
    "                {",
    "                    _youtubeLookupTrackKey = null;",
    "                    _youtubeLookupUrl = null;",
    "                }",
    "                return;",
    "            }",
    "            lock (_youtubeLookupLock)",
    "            {",
    "                if (string.Equals(_youtubeLookupTrackKey, key, StringComparison.OrdinalIgnoreCase))",
    "                {",
    "                    return;",
    "                }",
    "                _youtubeLookupTrackKey = key;",
    "                _youtubeLookupUrl = null;",
    "            }",
    '            string artist = metadata.TryGetValue("Artist", out string currentArtist)',
    "                && !string.IsNullOrWhiteSpace(currentArtist)",
    "                    ? currentArtist",
    '                    : metadata.TryGetValue("AlbumArtist", out string albumArtist) ? albumArtist : null;',
    '            metadata.TryGetValue("TrackTitle", out string title);',
    "            Task.Run(async () =>",
    "            {",
    "                try",
    "                {",
    "                    string youtubeUrl = await YouTubeLinkResolver.FindAsync(artist, title).ConfigureAwait(false);",
    "                    if (_isClosing)",
    "                    {",
    "                        return;",
    "                    }",
    "                    lock (_youtubeLookupLock)",
    "                    {",
    "                        if (!string.Equals(_youtubeLookupTrackKey, key, StringComparison.OrdinalIgnoreCase))",
    "                        {",
    "                            return;",
    "                        }",
    "                        _youtubeLookupUrl = youtubeUrl;",
    "                    }",
    "                    if (!string.IsNullOrWhiteSpace(youtubeUrl))",
    "                    {",
    "                        PlayState currentState = _mbApiInterface.Player_GetPlayState();",
    "                        if (currentState == PlayState.Playing || currentState == PlayState.Paused)",
    "                        {",
    "                            UpdateDiscordPresence(currentState);",
    "                        }",
    "                    }",
    "                }",
    "                catch (Exception ex)",
    "                {",
    '                    Debug.WriteLine("DiscordBee YouTube lookup failed: " + ex.Message);',
    "                }",
    "            });",
    "        }",
    "",
    "        private string GetYouTubeUrlForTrack(Dictionary<string, string> metadata)",
    "        {",
    "            string key = GetYouTubeLookupKey(metadata);",
    "            if (string.IsNullOrWhiteSpace(key))",
    "            {",
    "                return null;",
    "            }",
    "            lock (_youtubeLookupLock)",
    "            {",
    "                return string.Equals(_youtubeLookupTrackKey, key, StringComparison.OrdinalIgnoreCase)",
    "                    ? _youtubeLookupUrl",
    "                    : null;",
    "            }",
    "        }",
    "",
]
methods = "\n".join(method_lines)
main_text = main_text.replace(update_anchor, methods + update_anchor, 1)

# Trigger one lookup for each newly playing track.
metadata_pattern = re.compile(
    r"(?m)^(?P<indent>[ \t]*)var metaDataDict = GenerateMetaDataDictionary\(\);\r?\n"
    r"(?P=indent)RichPresence _discordPresence = new RichPresence"
)
main_text, metadata_count = metadata_pattern.subn(
    lambda match: (
        f"{match.group('indent')}var metaDataDict = GenerateMetaDataDictionary();\n"
        f"{match.group('indent')}StartYouTubeLookup(metaDataDict, playerGetPlayState);\n"
        f"{match.group('indent')}RichPresence _discordPresence = new RichPresence"
    ),
    main_text,
    count=1,
)
if metadata_count != 1:
    raise SystemExit("Could not uniquely locate the metadata/presence block in DiscordBee.cs.")

# Replace the existing button builder while retaining DiscordBee's configured
# first button and using the configured second button when no YouTube link exists.
button_pattern = re.compile(
    r"(?ms)^(?P<indent>[ \t]*)var buttons = new List<Button>\(\);\r?\n.*?"
    r"(?=^[ \t]*if \(buttons\.Any\(\)\))"
)
button_lines = [
    "            var buttons = new List<Button>();",
    "            if (",
    "                _settings.Button1Enabled",
    "                && tryCreateButton(_settings.ButtonLabel, _settings.ButtonUrl, out var button1)",
    "            )",
    "            {",
    "                buttons.Add(button1);",
    "            }",
    "",
    "            string youtubeUrl = GetYouTubeUrlForTrack(metaDataDict);",
    '            if (!string.IsNullOrWhiteSpace(youtubeUrl) && tryCreateButton("Listen on YouTube", youtubeUrl, out var youtubeButton))',
    "            {",
    "                buttons.Add(youtubeButton);",
    "            }",
    "            else if (",
    "                _settings.Button2Enabled",
    "                && tryCreateButton(_settings.ButtonLabel2, _settings.ButtonUrl2, out var button2)",
    "            )",
    "            {",
    "                buttons.Add(button2);",
    "            }",
    "",
]
new_button_code = "\n".join(button_lines)
main_text, button_count = button_pattern.subn(new_button_code, main_text, count=1)
if button_count != 1:
    raise SystemExit("Could not locate the DiscordBee buttons section in DiscordBee.cs.")

# Add the helper file to the old-style C# project.
project_anchor = '    <Compile Include="ValidationHelpers.cs" />\n'
if project_text.count(project_anchor) != 1:
    raise SystemExit("Could not uniquely locate ValidationHelpers.cs in DiscordBee.csproj.")
project_text = project_text.replace(
    project_anchor,
    '    <Compile Include="YouTubeLinkResolver.cs" />\n' + project_anchor,
    1,
)

# Only write after all expected source markers have been found.
shutil.copy2(MAIN, MAIN.with_suffix(MAIN.suffix + ".backup"))
shutil.copy2(PROJECT, PROJECT.with_suffix(PROJECT.suffix + ".backup"))
MAIN.write_text(main_text, encoding="utf-8-sig", newline="\n")
PROJECT.write_text(project_text, encoding="utf-8-sig", newline="\n")
print("DiscordBee source patched successfully.")
print("Backups created: DiscordBee.cs.backup and DiscordBee.csproj.backup")
