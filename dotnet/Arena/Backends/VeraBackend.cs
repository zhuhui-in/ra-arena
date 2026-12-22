using System.Buffers;
using System.ComponentModel;
using System.Diagnostics;
using System.Text;
using System.Text.Json;

namespace RaArena;

internal sealed class VeraBackend(string map, string game, string host, string? viewer, string mode, string timing,
    Func<ProcessStartInfo>? testHost = null, MapCatalog? catalog = null, bool review = false) : IEngineBackend
{
    internal const int TickMs = 22;
    internal const int LogicFps = 1000 / TickMs; // Host MatchConfig::hz(): the integer replay clock.
    private string? _mapSnapshot;
    private string? _verifiedMapHash;
    private JsonElement? _mapInfo;
    private StockLayer? _stockLayer;
    private bool _orderReceipts;
    private bool _ruleChunks;
    private bool _terrainGems;
    private bool _harvestCargo;
    public string Engine => "vera20k";
    public MatchLimits Limits(ArenaConfig cfg) => MatchLimits.Resolve(cfg, LogicFps, null);
    public string TraceMap => Path.GetFileName(map);
    public string EffectiveTiming(string requested) => requested;
    private bool _multiSeat;
    private bool _terrainDelta;
    private bool _mapObjects;
    private bool _playerRoster;
    private bool _ownVeterancy;
    private bool _publicVisuals;
    private bool _undeploy;
    private bool _mapKnowledge;
    private bool _strategicMovement;
    private bool _nativePaths;

    internal static string RequireHost(string? overridePath, string root)
    {
        string host = Executable(overridePath, root, "release", "ra-arena-vera");
        if (!File.Exists(host))
            throw new ArgumentException($"VERA host not found: {host}. Run cargo build --release --locked -p ra-arena-vera, or pass --vera-host FILE.");
        return host;
    }

    public static VeraBackend Create(RunOptions options, string root, string map, string basePath, MapCatalog? catalog, bool adaptive = false)
    {
        string host = adaptive
            ? Executable(options.VeraHost, root, "release", "ra-arena-vera-adaptive")
            : RequireHost(options.VeraHost, root);
        if (!File.Exists(host))
            throw new ArgumentException($"Missing native-vera host {host}. Run python tools/build-native-vera.py or supply --vera-host FILE.");
        string? viewer = options.Mode == "spectate"
            ? Executable(options.VeraViewer, root, "fast", "ra-arena-viewer") : null;
        if (string.IsNullOrWhiteSpace(map)) throw new ArgumentException("Specify a VERA map name or file");
        if (catalog is not null)
            map = catalog.IsRetail ? catalog.Filename : catalog.CommunityPath(root);
        else
        {
            string candidate = Path.GetFullPath(map, basePath);
            if (Path.IsPathRooted(map) || map.Contains('/') || map.Contains('\\') || File.Exists(candidate))
            {
                if (!File.Exists(candidate)) throw new ArgumentException($"VERA map file not found: {candidate}");
                map = candidate;
            }
        }
        return new(map, GameDir.Resolve(options.Game, root), host, viewer, options.Mode, options.Timing.Mode, catalog: catalog, review: options.Review);
    }

    /// Seats and start waypoints the map allows, read by the host's own map loader.
    public async Task<MapSeats> MapSeatsAsync(CancellationToken ct)
    {
        var root = await ReadInfoAsync("map-info", "--name", map, ct);
        var seats = MapSeats.FromHost(root);
        _mapInfo = root;
        return seats;
    }

    private async Task<JsonElement> ReadInfoAsync(string verb, string option, string value, CancellationToken ct)
    {
        var info = StartInfo(host, verb, option, value, "--ra2-dir", game);
        info.RedirectStandardError = true;
        using var process = Process.Start(info) ?? throw new InvalidOperationException($"VERA {verb} did not start");
        var stdout = process.StandardOutput.ReadToEndAsync(ct);
        var stderr = process.StandardError.ReadToEndAsync(ct);
        try
        {
            await process.WaitForExitAsync(ct);
            if (process.ExitCode != 0)
            {
                string error = (await stderr).Trim();
                if (verb == "mode-info") throw new ArgumentException($"Could not load VERA mode {value}: {error}");
                throw new ArgumentException(error.Contains("unknown option") || error.Contains("ra-arena-vera run")
                    ? "This VERA host predates multi-seat matches; rebuild ra-arena-vera"
                    : $"Could not read map seats for {map}: {error}");
            }
            using var json = JsonDocument.Parse(await stdout);
            return json.RootElement.Clone();
        }
        finally { Stop(process); }
    }

    private static string Executable(string? path, string root, string profile, string name) => path is not null
        ? Path.GetFullPath(path)
        : Path.Combine(root, "target", profile, name + (OperatingSystem.IsWindows() ? ".exe" : ""));

    internal static void RecordHostVersion(Dictionary<string, object?> manifest, string? version)
    {
        manifest["hostVersion"] = version;
        // Unversioned legacy hosts cannot establish an upstream commit.
        var tokens = (version ?? "").Split([' ', ';', '(', ')'], StringSplitOptions.RemoveEmptyEntries);
        string? Field(string key) => tokens.FirstOrDefault(t => t.StartsWith(key + "=", StringComparison.Ordinal))?[(key.Length + 1)..];
        string? commit = Field("upstream");
        manifest["veraSubtreeCommit"] = commit is { Length: 40 } && commit.All(Uri.IsHexDigit) ? commit : null;
        manifest["veraVersion"] = Field("vera");
        manifest["veraPatch"] = Field("patch");
        manifest["veraReplayVersion"] = int.TryParse(Field("replay"), out int replay) ? replay : null;
        manifest["veraStartupVersion"] = int.TryParse(Field("startup"), out int startup) ? startup : null;
    }

    public async Task PrepareAsync(ArenaConfig cfg, string output, Dictionary<string, object?> manifest, CancellationToken ct)
    {
        if (Assets.IsWithin(game, output)) throw new ArgumentException("--out must be outside the retail game directory");
        string? hostVersion = await VersionAsync(host, ct);
        RecordHostVersion(manifest, hostVersion);
        if (cfg.Adaptive != (hostVersion?.Contains("native-vera-v1", StringComparison.Ordinal) == true))
            throw new ArgumentException("Host and native-vera configuration disagree. Use the matching host or omit --vera-host.");
        if (manifest.GetValueOrDefault("trace") is "compact" &&
            hostVersion?.Contains("trace-views-v1", StringComparison.Ordinal) != true)
            throw new ArgumentException("compact requires a VERA host with trace-views-v1");
        if (!cfg.Shroud && hostVersion?.Contains("shroud-v1", StringComparison.Ordinal) != true)
            throw new ArgumentException("shroud: false requires a VERA host with shroud-v1");
        if (cfg.Crates && hostVersion?.Contains("crates-v1", StringComparison.Ordinal) != true)
            throw new ArgumentException("crates: true requires a VERA host with crates-v1");
        if (cfg.GameMode is { } selected)
        {
            if (hostVersion?.Contains("stock-mode-v1", StringComparison.Ordinal) != true ||
                !hostVersion.Contains("stock-layer-hash-v2", StringComparison.Ordinal) ||
                !hostVersion.Contains("match-info-v1", StringComparison.Ordinal) ||
                !hostVersion.Contains("public-rules-v3", StringComparison.Ordinal))
                throw new ArgumentException("Explicit modes require stock-mode-v1, stock-layer-hash-v2, match-info-v1 and public-rules-v3");
            if (cfg.UnverifiedObjective && !hostVersion.Contains("unverified-objective-v1", StringComparison.Ordinal))
                throw new ArgumentException("Experimental objectives require unverified-objective-v1");
            if (!hostVersion.Contains("stock-layer-pin-v1", StringComparison.Ordinal))
                throw new ArgumentException("Explicit modes require stock-layer-pin-v1 for preflight");
            if (!hostVersion.Contains("map-pin", StringComparison.Ordinal))
                throw new ArgumentException("Explicit modes require map-pin for preflight");
            var stock = StockMode.Resolve(selected);
            var layer = await ReadInfoAsync("mode-info", "--stock-mode",
                stock.OriginalRow.ToString(System.Globalization.CultureInfo.InvariantCulture), ct);
            _stockLayer = StockLayer.Read(layer, stock);
            manifest["selectedMode"] = stock;
            manifest["stockLayer"] = _stockLayer;
            var forced = new
            {
                cfg.StartingCredits, cfg.UnitCount, bases = cfg.FullGame, shortGame = cfg.ShortGame ?? cfg.FullGame,
                cfg.Superweapons, mcvRedeploy = cfg.McvRedeploy ?? false, fogOfWar = cfg.FogOfWar ?? false,
                shroud = cfg.Shroud, crates = cfg.Crates, allyChangeAllowed = false,
                cfg.AllowPowerToggle, cfg.AllowSetArchive, cfg.AllowPaidSuperweapons
            };
            manifest["forcedOptions"] = forced;
            manifest["forcedOptionsSha256"] = Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(
                JsonSerializer.SerializeToUtf8Bytes(forced, Program.Json))).ToLowerInvariant();
            if (cfg.Scenario is not null && cfg.ScenarioOptionsHash != (string?)manifest["forcedOptionsSha256"])
                throw new ArgumentException("Scenario forced options differ from reviewed declaration");
            if (_mapInfo is null) await MapSeatsAsync(ct);
            if (selected == "yr:cooperative")
            {
                var coopMap = _mapInfo!.Value;
                if (!hostVersion.Contains("coop-seats-v1", StringComparison.Ordinal) ||
                    coopMap.GetProperty("maxSeats").GetInt32() != 4 ||
                    !coopMap.GetProperty("starts").EnumerateArray().Select(n => n.GetInt32()).Order().SequenceEqual([0, 1, 2, 3]) ||
                    !coopMap.TryGetProperty("catalogCandidates", out var entries) ||
                    !entries.EnumerateArray().Any(entry => entry.GetProperty("modeTags").EnumerateArray()
                        .Any(tag => tag.GetString() == "cooperative")))
                    throw new ArgumentException("Cooperative requires coop-seats-v1 and a four-start retail cooperative map");
                manifest["unverifiedObjective"] = cfg.UnverifiedObjective;
            }
            if (cfg.Lobby is { } lobby)
            {
                var declaration = cfg.LobbyMap ?? throw new ArgumentException("Missing catalog review");
                lobby.Verify(declaration, _mapInfo!.Value);
                manifest["lobbyDeclaration"] = declaration;
                manifest["lobbyRulesApplied"] = cfg.LandRush;
                if (cfg.LandRush)
                {
                    manifest["mapCodeSha256"] = LobbySelection.LandRushSha256;
                    manifest["lobbyRuleSource"] = "verified-stock-equivalent";
                }
                manifest["unverifiedObjective"] = cfg.UnverifiedObjective;
            }
            if (cfg.Defense is { } policy && (!hostVersion.Contains($"defense-v{policy.Version}", StringComparison.Ordinal) ||
                !hostVersion.Contains("defense-clock-v1", StringComparison.Ordinal) ||
                _mapInfo!.Value.GetProperty("sourceSha256").GetString() != policy.MapSha256))
                throw new ArgumentException($"Defense requires defense-v{policy.Version}, defense-clock-v1 and the declared map digest");
            if (cfg.FixedAi is { } fixedAi)
            {
                manifest["fixedAi"] = fixedAi.Select(ai => new
                {
                    ai.Slot, ai.Resolve().Waypoint, ai.Side, ai.Team, ai.Difficulty
                }).ToArray();
            }
            manifest["maxCompetitorSeats"] = _mapInfo!.Value.GetProperty("maxSeats").GetInt32() - cfg.FixedCount;
            if (!cfg.Multi && cfg.Waypoints.Except(_mapInfo!.Value.GetProperty("starts").EnumerateArray()
                .Select(s => s.GetInt32())).Any())
                throw new ArgumentException("Requested waypoint is not a map start");
        }
        _orderReceipts = hostVersion?.Contains("order-receipts", StringComparison.Ordinal) == true;
        _multiSeat = hostVersion?.Contains("multi-seat", StringComparison.Ordinal) == true;
        // Old hosts reject the unknown config key, so it is written only after
        // the host advertises the gem projection in --version.
        _ruleChunks = cfg.GameMode is not null && hostVersion?.Contains("rule-chunks-v1", StringComparison.Ordinal) == true;
        if (_ruleChunks) manifest["ruleChunks"] = true;
        _terrainGems = hostVersion?.Contains("terrain-gems", StringComparison.Ordinal) == true;
        // Same strict-serde rule as terrainGems: the key is written only
        // after the host advertises the harvester cargo column in --version.
        _harvestCargo = hostVersion?.Contains("harvest-cargo", StringComparison.Ordinal) == true;
        // Diff terrain against each seat's previous view; older hosts reject the key.
        _terrainDelta = hostVersion?.Contains("terrain-delta", StringComparison.Ordinal) == true &&
            Environment.GetEnvironmentVariable("RA_ARENA_NO_TERRAIN_DELTA") != "1";
        manifest["terrainDelta"] = _terrainDelta;
        // Trees, walls and other map furniture on t rows plus garrison capacity.
        _mapObjects = hostVersion?.Contains("map-objects", StringComparison.Ordinal) == true;
        manifest["mapObjects"] = _mapObjects;
        _playerRoster = hostVersion?.Contains("player-roster", StringComparison.Ordinal) == true;
        manifest["playerRoster"] = _playerRoster;
        _ownVeterancy = hostVersion?.Contains("own-veterancy", StringComparison.Ordinal) == true;
        manifest["ownVeterancy"] = _ownVeterancy;
        _publicVisuals = hostVersion?.Contains("public-visuals-v1", StringComparison.Ordinal) == true;
        manifest["publicVisuals"] = _publicVisuals;
        _mapKnowledge = hostVersion?.Contains("map-knowledge", StringComparison.Ordinal) == true;
        manifest["mapKnowledge"] = _mapKnowledge;
        _undeploy = hostVersion?.TrimEnd(')').Split(';', StringSplitOptions.TrimEntries).Contains("undeploy", StringComparer.Ordinal) == true;
        manifest["undeploy"] = _undeploy;
        _strategicMovement = hostVersion?.Contains("strategic-movement", StringComparison.Ordinal) == true;
        manifest["strategicMovement"] = _strategicMovement;
        _nativePaths = _strategicMovement && hostVersion!.Contains("native-paths-v1", StringComparison.Ordinal);
        manifest["nativePaths"] = _nativePaths;
        if (cfg.Multi && !_multiSeat && testHost is null)
            throw new ArgumentException("This VERA host predates multi-seat matches; rebuild ra-arena-vera (cargo build --release --locked -p ra-arena-vera)");
        manifest["viewerVersion"] = viewer is not null ? await VersionAsync(viewer, ct) : null;
        manifest["map"] = map;
        if (catalog is not null) manifest["mapAlias"] = catalog.Alias;
        if (catalog is { IsRetail: true })
            manifest["mapSha256"] = await RetailMap.ResolveAsync(host, game, map, null, ct);
        if (Path.IsPathRooted(map))
        {
            // Both the verifier and follower can resolve loose maps one directory above the replay.
            string name = Path.GetFileName(map);
            if (new[] { "manifest.json", "standings.json", "qualification-table.json", "results.jsonl", "engine", "replays", "live", "bots", "logs", "trace", "videos", "review" }
                .Contains(name, StringComparer.OrdinalIgnoreCase))
                throw new ArgumentException("VERA map filename conflicts with an output artifact; rename it first");
            Directory.CreateDirectory(output);
            _mapSnapshot = Path.Combine(output, name);
            File.Copy(map, _mapSnapshot);
            manifest["mapSha256"] = Assets.FileHash(_mapSnapshot);
            if (catalog is not null && !Equals(manifest["mapSha256"], catalog.CommunitySha256))
                throw new InvalidDataException("Community map changed while preparing the match");
        }
        if (review && _mapInfo is null) await MapSeatsAsync(ct);
        if (_mapInfo is { } meta && meta.TryGetProperty("sourceSha256", out var source) &&
            source.GetString() is { } hash)
        {
            if (hash.Length != 64 || !hash.All(char.IsAsciiHexDigit) ||
                manifest.TryGetValue("mapSha256", out var expected) &&
                !hash.Equals(expected as string, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("VERA map source changed after preflight");
            manifest["mapSha256"] = hash;
            _verifiedMapHash = hash;
            manifest["mapInfo"] = meta;
        }
        if ((review || cfg.GameMode is not null) && _verifiedMapHash is null)
            throw new InvalidDataException("Explicit modes and review require map-info sourceSha256");
        manifest["tickMs"] = TickMs;
        manifest["maxOrdersPerStep"] = cfg.MaxOrdersPerStep;
        manifest["hostPace"] = mode == "spectate" || timing == "realtime" ? "realtime" : "unpaced";
        manifest["decisionDeadlineMs"] = timing == "realtime" ? cfg.IntervalFrames * TickMs : null;
    }

    public async Task<RoundObservation> RunRoundAsync(ArenaConfig cfg, MatchLimits limits, Round round, RoundBots bots, string output,
        CancellationToken ct)
    {
        string name = $"round-{round.Id}";
        string config = InDirectory("engine", ".json"), replay = InDirectory("replays", ".json");
        string? live = mode == "spectate" ? InDirectory("live", ".jsonl") : null;
        // Write through a dictionary so optional fields can be omitted entirely:
        // the host's strict serde rejects unknown keys even when they are null.
        var doc = new Dictionary<string, object?>
        {
            ["map"] = _mapSnapshot ?? map,
            ["seed"] = round.Seed,
            ["rules"] = cfg.Rules,
            ["bases"] = cfg.FullGame,
            ["shortGame"] = cfg.ShortGame ?? cfg.FullGame,
            ["unitCount"] = cfg.UnitCount,
            ["startingCredits"] = cfg.StartingCredits,
            ["superweapons"] = cfg.FullGame && cfg.Superweapons,
            ["allowPowerToggle"] = cfg.AllowPowerToggle,
            ["allowSetArchive"] = cfg.AllowSetArchive,
            ["allowPaidSuperweapons"] = cfg.AllowPaidSuperweapons,
            ["tickMs"] = TickMs,
            ["intervalFrames"] = cfg.IntervalFrames,
            ["maxOrdersPerStep"] = cfg.MaxOrdersPerStep,
            ["maxFrames"] = limits.MaxFrames,
            ["seats"] = round.Seats is { } seats
                ? seats.Select((seat, i) => SeatDoc(seat.Name, seat.Side, i, seat.Waypoint, seat.Team, seat.Native, seat.Difficulty)).ToArray()
                : round.Bots.Select((bot, i) => SeatDoc(bot, round.Sides is { } rs && i < rs.Length ? rs[i] : (i == 1 ? cfg.NativeAiSide : null) ?? cfg.Side,
                    i, round.Waypoint(cfg, i), null, false, i == 1 ? Round.NativeDifficulty(bot) : null)).ToArray(),
        };
        if (cfg.LandRush) doc["landRushSha256"] = LobbySelection.LandRushSha256;
        if (cfg.UnverifiedObjective) doc["unverifiedObjective"] = true;
        if (cfg.Defense is { } policy) doc["defense"] = policy;
        if (cfg.NativeAiSide is { } nativeAiSide)
            doc["nativeAiSide"] = nativeAiSide;
        if (cfg.GameMode is { } selected)
        {
            doc["mapSha256"] = _verifiedMapHash ?? throw new InvalidOperationException("Missing map preflight");
            doc["stockMode"] = StockMode.Resolve(selected).OriginalRow;
            doc["stockLayer"] = _stockLayer ?? throw new InvalidOperationException("Missing stock mode preflight");
        }
        if (cfg.McvRedeploy is { } redeploy)
            doc["mcvRedeploy"] = redeploy;
        if (cfg.Crates) doc["crates"] = true;
        if (!cfg.Shroud) doc["shroud"] = false;
        doc["fogOfWar"] = cfg.FogOfWar == true;
        if (cfg.InitialUnits is { Length: > 0 } initialUnits)
        {
            int seatCount = round.Seats?.Length ?? round.Bots.Length;
            if (initialUnits.Any(u => u.Seat >= seatCount))
                throw new ArgumentException("initialUnits seat exceeds the round's seats");
            doc["initialUnits"] = initialUnits.Select(InitialUnitDoc).ToArray();
        }
        if (_ruleChunks) doc["ruleChunks"] = true;
        if (_terrainGems)
            doc["terrainGems"] = true;
        if (_harvestCargo)
            doc["harvestCargo"] = true;
        if (_terrainDelta)
            doc["terrainDelta"] = true;
        if (_mapObjects)
            doc["mapObjects"] = true;
        if (_playerRoster)
            doc["playerRoster"] = true;
        if (_ownVeterancy)
            doc["ownVeterancy"] = true;
        if (_publicVisuals) doc["publicVisuals"] = true;
        if (_undeploy) doc["undeploy"] = true;
        if (_mapKnowledge)
            doc["mapKnowledge"] = true;
        if (_strategicMovement)
            doc["strategicMovement"] = true;
        if (_nativePaths)
            doc["nativePaths"] = true;
        Assets.WriteJson(config, doc);
        ProcessStartInfo info = StartInfo(host, "run", "--config", config, "--ra2-dir", game,
            "--replay-out", replay, "--controller", "stdio");
        if (review)
        {
            info.ArgumentList.Add("--review-orders");
            info.ArgumentList.Add(InDirectory("engine", ".orders.jsonl"));
        }
        bool receipts = (_orderReceipts || testHost is not null) && bots.TraceSeat is not null;
        if (receipts) { info.ArgumentList.Add("--order-receipts"); info.ArgumentList.Add(bots.TraceSeat!.Value.ToString()); }
        if (live is not null) { info.ArgumentList.Add("--live-out"); info.ArgumentList.Add(live); }
        if (live is not null || timing == "realtime")
        {
            info.ArgumentList.Add("--live-pace");
            info.ArgumentList.Add("realtime");
        }
        if (testHost is not null) info = testHost();
        info.RedirectStandardInput = true;
        info.RedirectStandardError = true;
        info.StandardInputEncoding = new UTF8Encoding(false);
        using Process process = Process.Start(info) ?? throw new InvalidOperationException("VERA host did not start");
        Process? spectator = null;
        bool replayComplete = false;
        try
        {
            using var log = new StreamWriter(InDirectory("engine", ".stderr.log"), append: false);
            var diagnostics = CopyDiagnosticsAsync(process.StandardError, log);
            using var wall = CancellationTokenSource.CreateLinkedTokenSource(ct);
            wall.CancelAfter(TimeSpan.FromSeconds(limits.MatchSeconds));
            var metrics = new RoundMetrics(round.Bots.Length);
            try
            {
                var result = await DriveAsync(process.StandardOutput, process.StandardInput, cfg, round, limits.MaxFrames,
                    round.BotSeats(cfg), round.NativeSeats(cfg), round.ExpectedNativeDifficulty(cfg), bots, metrics, timing, receipts, _ruleChunks, _terrainGems, _terrainDelta, _mapObjects, () =>
                {
                    if (live is not null) spectator = LaunchViewer(live, output);
                }, wall.Token);
                if (result.Result.Status is "forfeit" or "invalid" && result.StateHash is null) return result;
                await process.WaitForExitAsync(ct).WaitAsync(TimeSpan.FromSeconds(10), ct);
                if (process.ExitCode != 0 || (testHost is null && !File.Exists(replay)))
                    return result with { Result = new("invalid", null, "VERA host did not complete; see engine stderr log"),
                        NativeBrutalVerified = false, NativeAiProof = null };
                if (cfg.Defense is not null && result.Result.Decision is { } decision)
                    await VerifyReplayAsync(config, replay, result, decision, wall.Token);
                if (cfg.MixedRules is not null || cfg.LandRush || cfg.UnverifiedObjective && result.Result.Status == "invalid")
                    await VerifyReplayAsync(config, replay, result, null, wall.Token, cfg.UnverifiedObjective);
                replayComplete = true;
                return result;
            }
            catch (OperationCanceledException) when (wall.IsCancellationRequested && !ct.IsCancellationRequested)
            {
                return metrics.Wrap(new("timeout", null, "VERA matchSeconds reached"),
                    metrics.Decisions, gameTimeFrames: metrics.Frames.Max());
            }
            catch (Exception e) when (e is InvalidDataException or IOException or TimeoutException or JsonException)
            {
                return metrics.Wrap(new("invalid", null, $"{e.Message}; see engine/{name}.stderr.log"),
                    metrics.Decisions, gameTimeFrames: metrics.Frames.Max());
            }
            finally
            {
                Stop(process);
                await diagnostics;
            }
        }
        finally
        {
            // The spectator never votes on a result or gates host progress.
            if (spectator is not null)
            {
                if (!replayComplete) Stop(spectator);
                spectator.Dispose(); // leave the finished match on screen, or until the user closes it
            }
            Stop(process);
        }

        string InDirectory(string directory, string extension) =>
            Path.Combine(Directory.CreateDirectory(Path.Combine(output, directory)).FullName, name + extension);
    }

    // Run after the round has ended and all bot workers have exited.
    internal async Task PublishReviewAsync(string output, int round, RoundObservation result, CancellationToken ct)
    {
        if (!review || result.StateHash is null || result.Result.Status is not ("finished" or "timeout")) return;
        string name = $"round-{round}";
        string replay = Path.Combine(output, "replays", name + ".json");
        string config = Path.Combine(output, "engine", name + ".json");
        string snapshots = Path.Combine(output, "engine", name + ".snapshots.jsonl");
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
        timeout.CancelAfter(TimeSpan.FromMinutes(10));
        await VerifyReplayAsync(config, replay, result, result.Result.Decision, timeout.Token, snapshots: snapshots);
        ReviewCommand.Publish(output, round, result, replay, snapshots, Path.Combine(output, "engine", name + ".orders.jsonl"));
    }

    private sealed record ReplayResult(string Status, string[] Winners, string MapSha256, string RulesHash, string? Reason = null);

    private async Task VerifyReplayAsync(string config, string replay, RoundObservation result,
        DefenseDecision? expected, CancellationToken ct, bool unverified = false, string? snapshots = null)
    {
        var info = StartInfo(host, "verify", "--ra2-dir", game, "--replay", replay, "--config", config);
        if (snapshots is not null)
        {
            info.ArgumentList.Add("--review-snapshots");
            info.ArgumentList.Add(snapshots);
        }
        info.RedirectStandardError = true;
        using var verifier = Process.Start(info) ?? throw new InvalidDataException("Replay verifier did not start");
        var errors = verifier.StandardError.ReadToEndAsync(ct);
        var output = verifier.StandardOutput.ReadToEndAsync(ct);
        try
        {
            await verifier.WaitForExitAsync(ct);
            if (verifier.ExitCode != 0)
                throw new InvalidDataException($"Replay failed verification: {(await errors).Trim()}");
            string[] lines = (await output).Split(['\r', '\n'], StringSplitOptions.RemoveEmptyEntries);
            string prefix = unverified ? "verified trial " :
                expected is null ? "verified stock " : "verified defense ";
            if (lines.Length != 2 || !lines[0].StartsWith(prefix, StringComparison.Ordinal) ||
                !lines[1].EndsWith($" final_tick={result.GameTimeFrames} hash={result.StateHash}", StringComparison.Ordinal))
                throw new InvalidDataException("Replay frame or state hash differs from live match");
            string proof = lines[0][prefix.Length..];
            if (expected is not null)
            {
                if (JsonSerializer.Deserialize<DefenseDecision>(proof, Program.Json) != expected)
                    throw new InvalidDataException("Defense replay and live decision disagree");
            }
            else if (JsonSerializer.Deserialize<ReplayResult>(proof, Program.Json) is not { Winners: not null } stock ||
                stock.MapSha256 != _verifiedMapHash || stock.RulesHash != result.RulesHash ||
                unverified && stock.Reason != result.Result.Reason ||
                stock.Status != result.Result.Status || !stock.Winners.SequenceEqual(result.Result.WinningSeats))
                throw new InvalidDataException("Replay and live result disagree");
        }
        finally { Stop(verifier); }
    }

    private Process? LaunchViewer(string live, string output)
    {
        try
        {
            if (viewer is null || !File.Exists(viewer))
            {
                Console.Error.WriteLine("VERA viewer not found; scoring continues. See docs/vera-viewer.md for build instructions.");
                return null;
            }
            // Wait briefly for the host to create the live replay file before launching the viewer
            // (avoids an os error 2 race on large/no-fog initial snapshots).
            var deadline = DateTime.UtcNow.AddSeconds(5);
            while (!File.Exists(live) && DateTime.UtcNow < deadline)
                Thread.Sleep(50);
            var info = StartInfo(viewer, "--arena-follow", live, "--ra2-dir", game);
            info.RedirectStandardOutput = false;
            info.CreateNoWindow = false;
            info.WorkingDirectory = output;
            var process = Process.Start(info);
            if (process is not null) Console.WriteLine($"VERA viewer PID {process.Id}: {live}");
            return process;
        }
        catch (Exception e) when (e is Win32Exception or InvalidOperationException or IOException)
        {
            Console.Error.WriteLine($"VERA viewer could not launch; scoring continues: {e.Message}");
            return null;
        }
    }

    // Optional seat fields are omitted entirely: the host's strict serde rejects unknown keys.
    private static Dictionary<string, object> InitialUnitDoc(InitialUnitSpec unit)
    {
        var row = new Dictionary<string, object> { ["seat"] = unit.Seat, ["type"] = unit.Type };
        if (unit.X is { } x) row["x"] = x;
        if (unit.Y is { } y) row["y"] = y;
        if (unit.Facing is { } facing) row["facing"] = facing;
        return row;
    }

    private static Dictionary<string, object> SeatDoc(string name, int side, int color, int waypoint, int? team, bool native, string? difficulty = null)
    {
        var seat = new Dictionary<string, object> { ["name"] = name, ["side"] = side, ["color"] = color, ["startWaypoint"] = waypoint };
        if (team is { } t) seat["team"] = t;
        if (native) seat["nativeAi"] = true;
        if (difficulty is not null and not "hard") seat["difficulty"] = difficulty;
        return seat;
    }

    private async Task<RoundObservation> DriveAsync(StreamReader stdout, StreamWriter stdin, ArenaConfig cfg, Round round,
        int maxFrames, int seats, int nativeSeats, string? expectedNativeDifficulty, RoundBots bots, RoundMetrics metrics, string timing, bool receipts,
        bool ruleChunks, bool terrainGems, bool terrainDelta, bool mapObjects, Action ready, CancellationToken ct)
    {
        var lines = new WireReader(stdout);
        string? initialMode = null;
        var mirrors = terrainDelta ? Enumerable.Range(0, seats).Select(_ => new TerrainMirror()).ToArray() : null;
        var profile = bots.Profile;
        var end = new Phase?[seats];
        var errors = new string?[seats];
        int seat = 0;
        int? previousBatchSeat = null;
        bool first = true;
        while (true)
        {
            int tick = metrics.Decisions;
            using var readTimeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
            readTimeout.CancelAfter(TimeSpan.FromSeconds(first ? cfg.LoadSeconds : 60));
            NativeView view;
            try
            {
                string header = await lines.LineAsync(cfg.GameMode is null ? 4096 : BotProtocol.MaxRuleBytes + 64, readTimeout.Token);
                if (first && cfg.GameMode is { } modeId && bots.Opening is null)
                {
                    if (!header.StartsWith("MATCH ", StringComparison.Ordinal))
                        throw new InvalidDataException("Missing VERA match-info-v1 opening");
                    using var start = JsonDocument.Parse(header[6..]);
                    if (cfg.MixedRules is { } pin && (!start.RootElement.TryGetProperty("rulesHash", out var rules) ||
                        rules.GetString() != pin))
                        throw new InvalidDataException("Mixed rules differ from approved version");
                    var actualMode = start.RootElement.GetProperty("mode");
                    _stockLayer!.Verify(actualMode);
                    initialMode = actualMode.GetRawText();
                    bots.Opening = StockMode.Resolve(modeId).Opening(start.RootElement, cfg, bots.TotalSeats - cfg.FixedCount);
                    header = await lines.LineAsync(BotProtocol.MaxRuleBytes + 64, readTimeout.Token);
                }
                if (header.StartsWith("RECEIPT ", StringComparison.Ordinal))
                {
                    if (!receipts || bots.TraceSeat is not { } receiptSeat ||
                        bots.TraceAt(receiptSeat) is not { Submitted: true, Resolved: false } row ||
                        !header.StartsWith($"RECEIPT {receiptSeat} {metrics.Sent[receiptSeat]} ", StringComparison.Ordinal))
                        throw new InvalidDataException("Unexpected VERA order receipt");
                    string bits = header[(header.LastIndexOf(' ') + 1)..];
                    if (bits.Length != row.Orders.Length || bits.Any(c => c is not ('0' or '1')))
                        throw new InvalidDataException("Malformed VERA order receipt");
                    row.Resolve(bits.Select(c => c == '1' ? ("admitted", (string?)null) : ("invalidated", "not_admitted")));
                    continue;
                }
                if (previousBatchSeat is { } rejected && header == $"REJECT {rejected} {metrics.Sent[rejected]}")
                {
                    bots.TraceAt(rejected)?.Resolve("rejected", "engine_validation");
                    errors[rejected] = "invalid_action";
                    return Wrap(Tournament.BotForfeit(errors, bots.TotalSeats)!, tick + (seat == 0 ? 0 : 1));
                }
                previousBatchSeat = null;
                if (header.StartsWith("RESULT ", StringComparison.Ordinal))
                {
                    var (result, proof) = ParseResult(header[7..], end, metrics, maxFrames, nativeSeats, expectedNativeDifficulty, seat, cfg.UnverifiedObjective);
                    if (cfg.GameMode is { } selected)
                    {
                        StockMode.Resolve(selected).Verify(metrics.EffectiveMode, cfg);
                        if (metrics.EffectiveMode?.GetRawText() != initialMode)
                            throw new InvalidDataException("VERA mode metadata changed during the match");
                    }
                    if (cfg.Defense is { } defense)
                        defense.Verify(result, round, metrics.Frames[0], metrics.RulesHash);
                    else if (result.Decision is not null)
                        throw new InvalidDataException("Unexpected defense result");
                    if (await bots.DrainAsync(ct) is { } lateFault) result = lateFault;
                    return Wrap(result, tick, proof);
                }
                RulePacket? packet = null;
                bool parts = ruleChunks && header.StartsWith("RULESET ", StringComparison.Ordinal);
                if (cfg.GameMode is not null && (parts || header.StartsWith($"RULES {seat} ", StringComparison.Ordinal)))
                {
                    byte[] data = parts ? await RuleChunks.ReadAsync(header, seat, lines.LineAsync, readTimeout.Token)
                        : Encoding.UTF8.GetBytes(header[$"RULES {seat} ".Length..]);
                    if (!parts && data.Length > (ruleChunks ? BotProtocol.RuleChunkBytes : BotProtocol.MaxRuleBytes))
                        throw new InvalidDataException("Oversized inline VERA rule packet");
                    packet = JsonSerializer.Deserialize<RulePacket>(data, Program.Json)
                        ?? throw new InvalidDataException("Missing public rule records");
                    if (packet.Types is null or { Length: > BotProtocol.MaxPublicTypes } || packet.Prerequisites is null)
                        throw new InvalidDataException("Invalid public rule count");
                    header = await lines.LineAsync(4096, readTimeout.Token);
                }
                if (header != $"VIEW {seat}" || end[seat] is not null)
                    throw new InvalidDataException("Unexpected VERA seat or message");
                var snapshot = await lines.ViewAsync(readTimeout.Token);
                long parseStarted = profile is null ? 0 : Stopwatch.GetTimestamp();
                view = NativeView.ParseVera(snapshot.Span, terrainGems, mirrors?[seat], mapObjects);
                if (cfg.GameMode is not null && view.Phase == Phase.Playing)
                    bots.ProjectRules(seat, view, packet?.Types ?? [], packet?.Prerequisites, cfg.Defense, round.Team(seat));
                else if (packet is not null)
                    throw new InvalidDataException("Unexpected public rules at game end");
                if (profile is not null)
                {
                    profile.ParseMs += PipelineProfile.Elapsed(parseStarted);
                    profile.ParsedViews++;
                    profile.ViewBytes += snapshot.Length;
                }
            }
            catch (OperationCanceledException) when (!ct.IsCancellationRequested)
            {
                throw new TimeoutException("VERA host stopped responding");
            }
            if (view.Ack != metrics.Sent[seat] || view.Frame > maxFrames || view.Frame < metrics.Frames[seat] ||
                seat > 0 && view.Frame != metrics.Frames[0])
                throw new InvalidDataException("VERA frame or acknowledgment mismatch");
            metrics.Frames[seat] = view.Frame;
            if (bots.TraceAt(seat) is { Submitted: true, Resolved: false } prior)
                prior.Resolve("unknown", "acknowledged_without_receipt");
            if (first) { first = false; ready(); }
            if (view.Phase == Phase.Playing)
            {
                if (end[0] is not null || view.Frame != tick * cfg.IntervalFrames || view.Frame >= maxFrames)
                    throw new InvalidDataException("Unexpected VERA playing frame");
                metrics.Observe(seat, view);
                long decideStarted = profile is null ? 0 : Stopwatch.GetTimestamp();
                var decision = await bots.DecideAsync(seat, view, tick, ct, timing == "realtime"
                    ? TimeSpan.FromMilliseconds(cfg.IntervalFrames * TickMs) : null);
                if (profile is not null) profile.DecideMs += PipelineProfile.Elapsed(decideStarted);
                if (bots.HardStallOutcome is { } stall) return Wrap(stall, tick + 1);
                errors[seat] = decision.Error;
                if (seat == seats - 1 && Tournament.BotForfeit(errors, bots.TotalSeats) is { } fault) return Wrap(fault, tick + 1);
                long replyStarted = profile is null ? 0 : Stopwatch.GetTimestamp();
                string reply = Vr1Orders.Wait(seat);
                metrics.RecordStep(seat, decision.Orders.Length);
                if (decision.Orders.Length != 0)
                {
                    var fields = decision.Orders.Select(order =>
                    {
                        metrics.Record(seat, order);
                        return Vr1Orders.Encode(order);
                    }).ToArray();
                    if (view.SdkVersion == 6) previousBatchSeat = seat;
                    reply = Vr1Orders.Reply(view.SdkVersion, seat, metrics.Sent[seat], fields);
                }
                await stdin.WriteLineAsync(reply.AsMemory(), ct).WaitAsync(ct);
                await stdin.FlushAsync(ct).WaitAsync(ct);
                if (profile is not null) profile.HostReplyMs += PipelineProfile.Elapsed(replyStarted);
                if (decision.Orders.Length != 0 && bots.TraceAt(seat) is { } submitted) submitted.Submitted = true;
                if (seat == seats - 1) metrics.Decisions++;
            }
            else
            {
                if (view.Phase == Phase.NotReady || seat > 0 && end[0] is null)
                    throw new InvalidDataException("Unexpected VERA terminal phase");
                end[seat] = view.Phase;
            }
            seat = (seat + 1) % seats;
        }

        RoundObservation Wrap(Outcome result, int decisions, NativeAiProof? proof = null) =>
            metrics.Wrap(result, decisions, proof is { Difficulty: "hard" }, metrics.Frames.Max()) with { NativeAiProof = proof };
    }

    private sealed record RulePacket(PublicTypeRule[] Types, ulong? Prerequisites);

    private sealed record HostResult(string? Status, string? Winner, string? Reason, int Frames, int[]? OrdersSent,
        string? StateHash, string? RulesHash, string? MapHash, NativeAiProof? NativeAiProof,
        Dictionary<int, int>[]? OrdersPerStep, string[]? Winners = null,
        Dictionary<string, string>? Faults = null, int? Decisions = null, JsonElement? EffectiveMode = null, DefenseDecision? Decision = null,
        JsonElement? EndgameScores = null);

    private static (Outcome, NativeAiProof?) ParseResult(string json, Phase?[] end, RoundMetrics metrics,
        int maxFrames, int nativeSeats, string? expectedNativeDifficulty, int seat, bool unverified)
    {
        var result = JsonSerializer.Deserialize<HostResult>(json, Program.Json);
        int all = metrics.Sent.Length;
        // Older hosts report only the lone winner.
        string[] winners = result?.Winners ?? (result?.Winner is { } lone ? [lone] : []);
        bool known = winners.All(w => w.Length > 1 && w[0] == 'p' && int.TryParse(w.AsSpan(1), out int n) && n >= 1 && n <= all) &&
            winners.Distinct().Count() == winners.Length && winners.Length < all &&
            (result?.Winner is null ? winners.Length != 1 : winners.SequenceEqual([result.Winner]));
        Phase?[] expected = known ? Enumerable.Range(0, all).Select(i => (Phase?)(winners.Length == 0 ? Phase.Draw :
            winners.Contains(Tournament.Seat(i)) ? Phase.Win : Phase.Loss)).ToArray() : [];
        if (result is null || seat != 0 || expected.Length == 0 || !end.SequenceEqual(expected.Take(end.Length)) ||
            (unverified
                ? result.Status != "invalid" || result.Reason != Tournament.UnverifiedReason || winners.Length != 0
                : result.Status is not ("finished" or "timeout")) || string.IsNullOrWhiteSpace(result.Reason) ||
            result.Status == "timeout" && (winners.Length != 0 || result.Frames != maxFrames) ||
            !metrics.Frames.Take(end.Length).All(frame => frame == result.Frames) || result.OrdersSent is null ||
            !result.OrdersSent.SequenceEqual(metrics.Sent) || !ValidHash(result.StateHash) ||
            (result.RulesHash is not null && !ValidHash(result.RulesHash)) || (result.MapHash is not null && !ValidHash(result.MapHash)))
            throw new InvalidDataException("Invalid VERA RESULT or inconsistent terminal views");
        if (nativeSeats > 0 ? result.NativeAiProof is not { Human: false, CommandDriven: false } proof ||
                              proof.Difficulty != expectedNativeDifficulty ||
                              proof.NonPassiveHouses != all
                            : result.NativeAiProof is not null)
            throw new InvalidDataException("Invalid VERA RESULT native AI proof");
        if (result.OrdersPerStep is { } histogram && !metrics.MatchesHistogram(histogram))
            throw new InvalidDataException("VERA RESULT orders-per-step histogram mismatch");
        metrics.StateHash = result.StateHash;
        metrics.MapHash = result.MapHash;
        metrics.RulesHash = result.RulesHash;
        metrics.EffectiveMode = result.EffectiveMode;
        metrics.EndgameScores = result.EndgameScores;
        return (new(result.Status, result.Winner, result.Reason, Winners: winners.Length > 1 ? winners : null, Decision: result.Decision), result.NativeAiProof);

        static bool ValidHash(string? hash) => hash is { Length: 16 } && hash.All(char.IsAsciiHexDigit);
    }

    private sealed class WireReader(StreamReader input)
    {
        private readonly ArrayBufferWriter<char> _view = new(4096);
        private readonly char[] _chunk = new char[4096];
        private int _start, _end;

        public async Task<string> LineAsync(int max, CancellationToken ct)
        {
            var line = new StringBuilder();
            while (true)
            {
                if (_start == _end) await FillAsync(ct);
                int lf = Array.IndexOf(_chunk, '\n', _start, _end - _start);
                int count = (lf < 0 ? _end : lf) - _start;
                if (line.Length + count > max) throw new InvalidDataException("Oversized VERA protocol line");
                line.Append(_chunk, _start, count);
                _start += count;
                if (lf >= 0) { _start++; return line.ToString(); }
            }
        }

        // The returned view is only valid until the next ViewAsync call.
        public async Task<ReadOnlyMemory<char>> ViewAsync(CancellationToken ct)
        {
            const string end = "END\n";
            _view.ResetWrittenCount();
            int rowStart = 0;
            while (true)
            {
                if (_start == _end) await FillAsync(ct);
                int lf = Array.IndexOf(_chunk, '\n', _start, _end - _start);
                int count = (lf < 0 ? _end : lf + 1) - _start;
                if (_view.WrittenCount + count > NativeView.FileCap + end.Length)
                    throw new InvalidDataException("Oversized VERA view");
                _view.Write(_chunk.AsSpan(_start, count));
                _start += count;
                if (lf < 0) continue;
                if (_view.WrittenSpan[rowStart..].SequenceEqual(end)) return _view.WrittenMemory[..rowStart];
                rowStart = _view.WrittenCount;
                if (rowStart > NativeView.FileCap) throw new InvalidDataException("Oversized VERA view");
            }
        }

        private async Task FillAsync(CancellationToken ct)
        {
            _start = 0;
            _end = await input.ReadAsync(_chunk.AsMemory(), ct).AsTask().WaitAsync(ct);
            if (_end == 0) throw new InvalidDataException("VERA host closed stdout before RESULT");
        }
    }

    internal static ProcessStartInfo StartInfo(string executable, params string[] args)
    {
        var info = new ProcessStartInfo(executable)
        {
            UseShellExecute = false, RedirectStandardOutput = true, CreateNoWindow = true,
        };
        foreach (string arg in args) info.ArgumentList.Add(arg);
        return info;
    }

    private static async Task<string?> VersionAsync(string executable, CancellationToken ct)
    {
        if (!File.Exists(executable)) return null;
        try
        {
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
            timeout.CancelAfter(TimeSpan.FromSeconds(2));
            using var process = Process.Start(StartInfo(executable, "--version"));
            if (process is null) return null;
            try
            {
                string line = await new WireReader(process.StandardOutput).LineAsync(2048, timeout.Token);
                await process.WaitForExitAsync(timeout.Token);
                return process.ExitCode == 0 ? line.Trim() : null;
            }
            finally { Stop(process); }
        }
        catch (Exception e) when (e is Win32Exception or IOException or InvalidDataException ||
                                  e is OperationCanceledException && !ct.IsCancellationRequested) { return null; }
    }

    private static async Task CopyDiagnosticsAsync(StreamReader input, StreamWriter output)
    {
        try
        {
            char[] chunk = new char[4096];
            int remaining = 1_000_000;
            while (await input.ReadAsync(chunk.AsMemory()) is int n && n > 0)
            {
                int keep = Math.Min(remaining, n);
                if (keep > 0) await output.WriteAsync(chunk.AsMemory(0, keep));
                remaining -= keep;
            }
        }
        catch (IOException) { }
    }

    internal static void Stop(Process process)
    {
        try { if (!process.HasExited) process.Kill(entireProcessTree: true); process.WaitForExit(2000); }
        catch (Exception e) when (e is Win32Exception or InvalidOperationException) { }
    }

    public void Dispose() { }
}
