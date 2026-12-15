#!/usr/bin/env python3
"""Apply the Last.fm-to-YouTube button integration to DiscordBee source.

Run from the root of the DiscordBee checkout:
    python apply_patch.py

Targeted at the doujincafe/DiscordBee listening-activity-types branch inspected
for this patch. The script refuses to overwrite an already-patched tree.
"""
from pathlib import Path
import shutil

ROOT = Path.cwd()
MAIN = ROOT / "DiscordBee.cs"
PROJECT = ROOT / "DiscordBee.csproj"
HELPER = Path(__file__).with_name("YouTubeLinkResolver.cs")

if not MAIN.exists() or not PROJECT.exists():
    raise SystemExit("Run this script from the DiscordBee repository root (DiscordBee.cs and DiscordBee.csproj must be here).")
if not HELPER.exists():
    raise SystemExit("YouTubeLinkResolver.cs must be beside apply_patch.py.")

main_text = MAIN.read_text(encoding="utf-8-sig")
project_text = PROJECT.read_text(encoding="utf-8-sig")
if "StartYouTubeLookup(" in main_text or "YouTubeLinkResolver.cs" in project_text:
    raise SystemExit("This source tree already appears to contain the YouTube integration. No changes made.")

# 2) Add per-track lookup state to Plugin.
anchor = "        private string _freeImageHostCachePath;\n"
insert = (
    anchor
    + "        private readonly object _youtubeLookupLock = new object();\n"
    + "        private string _youtubeLookupTrackKey;\n"
    + "        private string _youtubeLookupUrl;\n"
    + "        private volatile bool _isClosing;\n"
)
if anchor not in main_text:
    raise SystemExit("Could not find the Plugin field insertion point in DiscordBee.cs; source version differs.")
main_text = main_text.replace(anchor, insert, 1)

# 3) Mark the plugin as closing before disposing the RPC client.
anchor = "        public void Close(PluginCloseReason _)\n        {\n            _discordClient.Dispose();\n        }"
replacement = "        public void Close(PluginCloseReason _)\n        {\n            _isClosing = true;\n            _discordClient.Dispose();\n        }"
if anchor not in main_text:
    raise SystemExit("Could not find Close(PluginCloseReason) in DiscordBee.cs; source version differs.")
main_text = main_text.replace(anchor, replacement, 1)

# 4) Insert async lookup helpers immediately before UpdateDiscordPresence.
anchor = "        private void UpdateDiscordPresence(PlayState playerGetPlayState)\n"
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

            string key = GetYouTubeLookupKey(metadata);
            if (string.IsNullOrWhiteSpace(key))
            {
                lock (_youtubeLookupLock)
                {
                    _youtubeLookupTrackKey = null;
                    _youtubeLookupUrl = null;
                }
                return;
            }

            lock (_youtubeLookupLock)
            {
                // Avoid repeating the network lookup on timer/volume updates for the same track.
                if (string.Equals(_youtubeLookupTrackKey, key, StringComparison.OrdinalIgnoreCase))
                {
                    return;
                }
                _youtubeLookupTrackKey = key;
                _youtubeLookupUrl = null;
            }

            string artist = metadata.TryGetValue("Artist", out string currentArtist)
                && !string.IsNullOrWhiteSpace(currentArtist)
                    ? currentArtist
                    : metadata.TryGetValue("AlbumArtist", out string albumArtist) ? albumArtist : null;
            metadata.TryGetValue("TrackTitle", out string title);

            Task.Run(async () =>
            {
                try
                {
                    string youtubeUrl = await YouTubeLinkResolver.FindAsync(artist, title).ConfigureAwait(false);
                    if (_isClosing)
                    {
                        return;
                    }

                    lock (_youtubeLookupLock)
                    {
                        // Ignore late results if the user has already changed tracks.
                        if (!string.Equals(_youtubeLookupTrackKey, key, StringComparison.OrdinalIgnoreCase))
                        {
                            return;
                        }
                        _youtubeLookupUrl = youtubeUrl;
                    }

                    if (!string.IsNullOrWhiteSpace(youtubeUrl))
                    {
                        PlayState currentState = _mbApiInterface.Player_GetPlayState();
                        if (currentState == PlayState.Playing || currentState == PlayState.Paused)
                        {
                            // Refresh the activity so the newly discovered button appears immediately.
                            UpdateDiscordPresence(currentState);
                        }
                    }
                }
                catch (Exception ex)
                {
                    Debug.WriteLine("DiscordBee YouTube lookup failed: " + ex.Message);
                }
            });
        }

        private string GetYouTubeUrlForTrack(Dictionary<string, string> metadata)
        {
            string key = GetYouTubeLookupKey(metadata);
            if (string.IsNullOrWhiteSpace(key))
            {
                return null;
            }
            lock (_youtubeLookupLock)
            {
                return string.Equals(_youtubeLookupTrackKey, key, StringComparison.OrdinalIgnoreCase)
                    ? _youtubeLookupUrl
                    : null;
            }
        }

'''
if anchor not in main_text:
    raise SystemExit("Could not find UpdateDiscordPresence insertion point in DiscordBee.cs; source version differs.")
main_text = main_text.replace(anchor, methods + anchor, 1)

# 5) Start lookup when a track presence is built.
anchor = "            var metaDataDict = GenerateMetaDataDictionary();\n            RichPresence _discordPresence = new RichPresence"
replacement = (
    "            var metaDataDict = GenerateMetaDataDictionary();\n"
    "            StartYouTubeLookup(metaDataDict, playerGetPlayState);\n"
    "            RichPresence _discordPresence = new RichPresence"
)
if anchor not in main_text:
    raise SystemExit("Could not find the metadata/presence block in DiscordBee.cs; source version differs.")
main_text = main_text.replace(anchor, replacement, 1)

# 6) Give the dynamically discovered YouTube URL priority for button 2.
old_buttons = '''            var buttons = new List<Button>();
            if (
                _settings.Button1Enabled
                && tryCreateButton(_settings.ButtonLabel, _settings.ButtonUrl, out var button1)
            )
            {
                buttons.Add(button1);
            }
            if (
                _settings.Button2Enabled
                && tryCreateButton(_settings.ButtonLabel2, _settings.ButtonUrl2, out var button2)
            )
            {
                buttons.Add(button2);
            }
'''
new_buttons = '''            var buttons = new List<Button>();
            if (
                _settings.Button1Enabled
                && tryCreateButton(_settings.ButtonLabel, _settings.ButtonUrl, out var button1)
            )
            {
                buttons.Add(button1);
            }

            string youtubeUrl = GetYouTubeUrlForTrack(metaDataDict);
            if (!string.IsNullOrWhiteSpace(youtubeUrl)
                && tryCreateButton("Listen on YouTube", youtubeUrl, out var youtubeButton))
            {
                // Discord supports up to two activity buttons. The discovered YouTube link
                // takes the second slot; the configured Button 2 is used when no match exists.
                buttons.Add(youtubeButton);
            }
            else if (
                _settings.Button2Enabled
                && tryCreateButton(_settings.ButtonLabel2, _settings.ButtonUrl2, out var button2)
            )
            {
                buttons.Add(button2);
            }
'''
if old_buttons not in main_text:
    raise SystemExit("Could not find the DiscordBee button block; source version differs.")
main_text = main_text.replace(old_buttons, new_buttons, 1)

# 7) Register the helper file in the old-style project.
anchor = '    <Compile Include="ValidationHelpers.cs" />\n'
if anchor not in project_text:
    raise SystemExit("Could not find the Compile Include insertion point in DiscordBee.csproj; source version differs.")
project_text = project_text.replace(
    anchor,
    '    <Compile Include="YouTubeLinkResolver.cs" />\n' + anchor,
    1
)

# Write backups and patched sources.
shutil.copy2(MAIN, MAIN.with_suffix(MAIN.suffix + ".backup"))
shutil.copy2(PROJECT, PROJECT.with_suffix(PROJECT.suffix + ".backup"))
MAIN.write_text(main_text, encoding="utf-8-sig")
PROJECT.write_text(project_text, encoding="utf-8-sig")
print("DiscordBee source patched. Backups: DiscordBee.cs.backup and DiscordBee.csproj.backup")
print("Open the solution in Visual Studio and build Release before installing the resulting plugin.")

