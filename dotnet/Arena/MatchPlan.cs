using System.Text.Json;

namespace RaArena;

internal sealed record ArenaConfig
{
    private int? _unitCount;
    private int[]? _waypoints, _rally;

    [System.Text.Json.Serialization.JsonIgnore(Condition = System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull)]
    public Dictionary<string, JsonElement>? Bots { get; init; }
    public bool TrustedBots { get; init; }
    public string Trace { get; init; } = "own";
    public string? TraceBot { get; init; }
    public int Seed { get; init; } = 61077;
    public int? ScenarioSeed { get; init; }
    public int Repeats { get; init; } = 1;
    public int[] Waypoints { get => _waypoints ?? [0, 1]; init => _waypoints = value ?? throw new ArgumentException("waypoints must not be null"); }
    public int[] Rally { get => _rally ?? [93, 106]; init => _rally = value ?? throw new ArgumentException("rally must not be null"); }
    internal int[]? ExplicitWaypoints => _waypoints;
    internal int[]? ExplicitRally => _rally;
    public string Rules { get; init; } = "tactical";
    public string? GameMode { get; init; }
    [System.Text.Json.Serialization.JsonIgnore(Condition = System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull)]
    public DefensePolicy? Defense { get; init; }
    [System.Text.Json.Serialization.JsonIgnore(Condition = System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull)]
    public ScenarioFile? Scenario { get; init; }
    [System.Text.Json.Serialization.JsonIgnore(Condition = System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull)]
    public LobbySelection? Lobby { get; init; }
    internal LobbyMap? LobbyMap { get; init; }
    internal bool LandRush => Lobby?.LandRushIni is not null;
    internal bool UnverifiedObjective => !LandRush && Defense is null && (GameMode == "yr:cooperative" ||
        Lobby is { } selected && LobbyMap?.Modes.Single(m => m.Tag == selected.Tag).UnverifiedObjective == true);
    internal string? MixedRules { get; init; }
    internal string? ScenarioOptionsHash { get; init; }
    public string? Map { get; init; }
    public string VeraMap { get; init; } = "XMP02T2.MAP";
    public bool? McvRedeploy { get; init; }
    public bool Crates { get; init; }
    public bool Shroud { get; init; } = true;
    public bool? FogOfWar { get; init; } = false;
    public bool? ShortGame { get; init; }
    public int Side { get; init; }
    public int? NativeAiSide { get; init; }
    /// Optional difficulty for 1v1 nativeAiSide skirmish: "easy", "normal"/"medium", or "hard"/"brutal" (default), or "vera".
    public string? NativeAiDifficulty { get; init; }
    /// Dev/self-test only: explicit frame-zero objects per seat (rules: tactical, unitCount: 0).
    [System.Text.Json.Serialization.JsonIgnore(Condition = System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull)]
    public InitialUnitSpec[]? InitialUnits { get; init; }
    public int UnitCount { get => _unitCount ?? (FullGame || InitialUnits is { Length: > 0 } ? 0 : 4); init => _unitCount = value; }
    public int StartingCredits { get; init; } = 10000;
    public bool Superweapons { get; init; }
    public bool AllowPowerToggle { get; init; }
    public bool AllowSetArchive { get; init; }
    public bool AllowPaidSuperweapons { get; init; }
    public int GameSpeed { get; init; } = 3;
    public int BotMs { get; init; } = 400;
    public int WorkerMemoryMb { get; init; } = 256;
    public int IntervalFrames { get; init; } = 16;
    public int MaxOrdersPerStep { get; init; } = 128;
    public int LoadSeconds { get; init; } = 45;
    public int? MatchSeconds { get; init; }
    public int? MaxFrames { get; init; }
    public int? MaxGameMinutes { get; init; }
    /// Multi-seat match: one entry per seat. A bot may appear more than once;
    /// "native-brutal" seats the engine's built-in Hard AI.
    public LineupSeat[]? Lineup { get; init; }
    [System.Text.Json.Serialization.JsonIgnore(Condition = System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull)]
    public FixedAiSeat[]? FixedAi { get; init; }
    // Select the engine before requesting the map's available seats.
    internal bool Adaptive => Skirmish && string.Equals(NativeAiDifficulty, "vera", StringComparison.OrdinalIgnoreCase)
        || Multi && (Lineup?.Any(s => s.Bot == Round.NativeVera) == true
            || FixedAi?.Any(s => string.Equals(s.Difficulty, "vera", StringComparison.OrdinalIgnoreCase)) == true
            || Fill == Round.NativeVera);
    internal int FixedCount => FixedAi?.Length ?? 0;
    /// Seat count: 2..8, or "max" for every start the map allows. Missing seats use fill.
    public JsonElement? Players { get; init; }
    public string? Fill { get; init; }
    /// Split seats without an explicit team round-robin into this many teams (2..4).
    public int? Teams { get; init; }
    [System.Text.Json.Serialization.JsonIgnore]
    public bool FullGame => Rules == "full";
    [System.Text.Json.Serialization.JsonIgnore]
    public bool Skirmish => NativeAiSide is not null;
    [System.Text.Json.Serialization.JsonIgnore]
    public bool Multi => Lineup is not null || Players is not null;
}

/// Catalog slots are one-based. The translated engine waypoint is never rotated.
internal sealed record FixedAiSeat(
    [property: System.Text.Json.Serialization.JsonRequired] int Slot,
    [property: System.Text.Json.Serialization.JsonRequired] int Side,
    int? Team = null, string Difficulty = "hard")
{
    internal LineupSeat Resolve()
    {
        if (Slot is < 1 or > 8 || string.IsNullOrWhiteSpace(Difficulty))
            throw new ArgumentException("fixedAi requires slot 1..8 and a native difficulty");
        return new(Round.NativeBotForDifficulty(Difficulty), Side, Team, Slot - 1);
    }
}

internal sealed record LineupSeat(string Bot, int? Side = null, int? Team = null, int? Waypoint = null);

/// Dev/self-test starting object. `seat` is zero-based and matches the round's seat order.
internal sealed record InitialUnitSpec(int Seat, string Type, int? X = null, int? Y = null, int? Facing = null);

/// Per-seat launch details of a multi-seat round. Native seats follow every bot seat.
internal sealed record RoundSeat(string Name, int Side, int? Team, int Waypoint, bool Native, string? Difficulty = null);

/// Seats a map allows and its authored start waypoints.
internal sealed record MapSeats(int Max, int[] Starts)
{
    internal static MapSeats FromHost(JsonElement root)
    {
        int max = root.GetProperty("maxSeats").GetInt32();
        int[] starts = root.GetProperty("starts").EnumerateArray().Select(e => e.GetInt32()).ToArray();
        if (max is < 0 or > MatchPlan.MaxSeats || starts.Any(s => s is < 0 or > 7) ||
            starts.Distinct().Count() != starts.Length || max > starts.Length ||
            root.TryGetProperty("capacity", out var capacity) &&
            max != Math.Min(MatchPlan.MaxSeats, Math.Min(starts.Length, capacity.GetInt32())))
            throw new InvalidDataException("Invalid map-info reply from VERA host");
        // Legacy readers expose only the indices. If coordinates are present,
        // they must cover exactly the same waypoints, once each.
        if (root.TryGetProperty("startCells", out var cells))
        {
            static bool Number(JsonElement row, string key, out int value)
            {
                value = 0;
                return row.TryGetProperty(key, out var field) && field.ValueKind == JsonValueKind.Number &&
                    field.TryGetInt32(out value) && value >= 0;
            }

            if (cells.ValueKind != JsonValueKind.Array || cells.GetArrayLength() != starts.Length)
                throw new InvalidDataException("Map start count differs from the advertised waypoints");
            var remaining = starts.ToHashSet();
            var positions = new HashSet<(int, int)>();
            foreach (var cell in cells.EnumerateArray())
                if (cell.ValueKind != JsonValueKind.Object || !Number(cell, "waypoint", out int index) ||
                    !remaining.Remove(index) || !Number(cell, "x", out int x) || !Number(cell, "y", out int y) ||
                    !positions.Add((x, y)))
                    throw new InvalidDataException("Missing, duplicate or invalid map start cell");
        }
        return new(max, starts);
    }
}

internal sealed record MatchLimits(int? MaxGameMinutes, int MaxFrames, int MatchSeconds, int EngineFps, int? GameSpeed)
{
    internal static MatchLimits Resolve(ArenaConfig cfg, int fps, int? gameSpeed)
    {
        int? minutes = cfg.MaxGameMinutes ?? (cfg.FullGame ? 10 : (int?)null);
        int frames = cfg.MaxFrames ?? (minutes is { } m ? m * 60 * fps : 4500);
        double seconds = (double)frames / fps;
        // Native YR runs in real time. Dividing by the selected rate already accounts
        // for its speed factor. VERA can run faster or slower than real time.
        int wall = cfg.MatchSeconds ?? (gameSpeed is not null
            ? (int)Math.Ceiling(seconds * 1.5) + cfg.LoadSeconds
            : Math.Max(1800, (int)Math.Ceiling(seconds * 3) + cfg.LoadSeconds));
        return new(minutes, frames, wall, fps, gameSpeed);
    }
}

/// Bots lists every seat (p1, p2, ...), including native AI seats ("native-brutal", "native-medium", "native-normal", "native-easy").
internal sealed record Round(int Id, int Seed, int GameId, string[] Bots, RoundSeat[]? Seats = null, int[]? Sides = null)
{
    public const string NativeBot = "native-brutal";
    public const string NativeVera = "native-vera";
    public const string NativeEasy = "native-easy";
    public const string NativeMedium = "native-medium";
    public const string NativeNormal = "native-normal";

    public static bool IsNativeBot(string name) => name is NativeBot or NativeVera or NativeEasy or NativeMedium or NativeNormal;

    public static string? NativeDifficulty(string name) => name switch
    {
        NativeEasy => "easy",
        NativeMedium or NativeNormal => "normal",
        NativeBot => "hard",
        NativeVera => "vera",
        _ => null,
    };

    public static string NativeBotForDifficulty(string? difficulty) => difficulty?.ToLowerInvariant() switch
    {
        "vera" => NativeVera,
        "easy" => NativeEasy,
        "normal" or "medium" => NativeMedium,
        null or "hard" or "brutal" => NativeBot,
        _ => throw new ArgumentException("nativeAiDifficulty must be easy, normal, medium, hard, brutal, or vera"),
    };

    public int Waypoint(ArenaConfig cfg, int seat) => Seats is { } seats ? seats[seat].Waypoint :
        cfg.Waypoints[cfg.Skirmish ? (Id - 1 + seat) % 2 : seat];

    public int? Team(int seat) => Seats?[seat].Team;

    /// Seats driven by an external bot; the rest are native AI.
    public int BotSeats(ArenaConfig cfg) => Seats is { } seats ? seats.Count(s => !s.Native) : cfg.Skirmish ? 1 : 2;

    public int CompetitorSeats(ArenaConfig cfg) => Bots.Length - cfg.FixedCount;

    public int NativeSeats(ArenaConfig cfg) => Bots.Length - BotSeats(cfg);

    public string? ExpectedNativeDifficulty(ArenaConfig cfg)
    {
        if (NativeSeats(cfg) == 0) return null;
        string[] diffs = Seats is { } seats
            ? seats.Where(s => s.Native).Select(s => s.Difficulty ?? "hard").ToArray()
            : Bots.Skip(BotSeats(cfg)).Select(b => NativeDifficulty(b) ?? "hard").ToArray();
        if (diffs.Length == 0) return null;
        return diffs.All(d => d == diffs[0]) ? diffs[0] : "mixed";
    }

    /// "a vs b vs c", or "a+b vs c+d" when seats play in teams.
    public string Matchup() => string.Join(" vs ", Enumerable.Range(0, Bots.Length)
        .GroupBy(i => Team(i) is { } team ? $"t{team}" : $"s{i}")
        .Select(side => string.Join("+", side.Select(i => Bots[i]))));
}

internal sealed record MatchPlan(ArenaConfig Settings, Dictionary<string, BotSpec> Bots, Round[] Rounds)
{
    /// --round for a multi-seat plan, applied once the map's seats are known.
    internal string? PendingRound { get; init; }
    /// Optional per-bot declared sides from bot.json ("sides": [0..9]).
    internal IReadOnlyDictionary<string, int[]?>? DeclaredSides { get; init; }

    /// Build multi-seat rounds now that the map's seats are known.
    internal MatchPlan ResolveSeats(MapSeats map)
    {
        if (!Settings.Multi) return this;
        var cfg = Settings;
        var lineup = (cfg.Lineup ?? []).ToList();
        int capacity = map.Max - cfg.FixedCount;
        if (capacity < 2 && cfg.FixedCount > 0)
            throw new ArgumentException("Map lacks two competitor starts after reserving fixedAi");
        int players;
        if (cfg.Players is not { } wanted) players = lineup.Count;
        else if (wanted.ValueKind == JsonValueKind.String && wanted.GetString() == "max") players = capacity;
        else if (wanted.ValueKind == JsonValueKind.Number && wanted.TryGetInt32(out int count)) players = count;
        else throw new ArgumentException("players must be 2..8 or \"max\"");
        if (players is < 2 or > MaxSeats) throw new ArgumentException($"players must be 2..{MaxSeats} (map allows {capacity})");
        if (players > capacity)
            throw new ArgumentException($"This map allows at most {capacity} seats; requested {players}");
        if (cfg.LobbyMap is { } declaration)
        {
            int total = players + cfg.FixedCount;
            if (declaration.MinPlayers is { } minimum && total < minimum)
                throw new ArgumentException($"Catalog MinPlayers requires {minimum} occupied slots including fixed AI");
            if (declaration.CompetitorSeats is { } available && players > available)
                throw new ArgumentException($"Catalog allows at most {available} competitor seats");
        }
        if (lineup.Count > players) throw new ArgumentException($"lineup lists {lineup.Count} seats but players is {players}");
        if (lineup.Count < players)
        {
            string fill = cfg.Fill ?? (Bots.Count == 1 ? Bots.Keys.Single() :
                throw new ArgumentException("Set fill to the bot that takes the remaining seats"));
            if (!Round.IsNativeBot(fill) && !Bots.ContainsKey(fill)) throw new ArgumentException("fill must name a configured bot or native-{easy,medium,normal,brutal,vera}");
            while (lineup.Count < players) lineup.Add(new(fill));
        }
        // Keep these last, even if competitors include ordinary native seats.
        foreach (var ai in cfg.FixedAi ?? []) lineup.Add(ai.Resolve());
        if (cfg.Adaptive && (!lineup.Any(s => s.Bot == Round.NativeVera)
            || lineup.Any(s => Round.IsNativeBot(s.Bot) && s.Bot != Round.NativeVera)))
            throw new ArgumentException("native-vera needs an active seat and cannot share a match with classic AI");
        // Stable: native seats are numbered after every bot seat.
        lineup = [.. lineup.Where(s => !Round.IsNativeBot(s.Bot)), .. lineup.Where(s => Round.IsNativeBot(s.Bot))];
        if (Round.IsNativeBot(lineup[0].Bot)) throw new ArgumentException("lineup needs at least one bot seat");
        if (lineup.Any(s => Round.IsNativeBot(s.Bot)) && !cfg.FullGame)
            throw new ArgumentException("native AI seats require rules: full");
        if (cfg.Teams is { } teamCount && teamCount is < 2 or > 4) throw new ArgumentException("teams must be 2..4");
        int?[] teams = lineup.Select((s, i) => s.Team ?? (i < players && cfg.Teams is { } t ? i % t : (int?)null)).ToArray();
        if (cfg.GameMode == "yr:cooperative" && (players != 2 || lineup.Take(2).Any(s => Round.IsNativeBot(s.Bot)) ||
            !teams.SequenceEqual(new int?[] { 0, 0, 1, 1 }) || !lineup.Skip(2).Select(s => s.Waypoint).ToHashSet().SetEquals([2, 3])))
            throw new ArgumentException("Cooperative requires two team 0 controllers and fixed team 1 AI slots 3 and 4");
        if (cfg.GameMode == "yr:teamgame" && teams.Any(t => t is null))
            throw new ArgumentException("teamgame requires a team for every seat");
        if (cfg.GameMode == "yr:freeforall" && teams.Any(t => t is not null))
            throw new ArgumentException("freeforall prohibits teams");
        if (teams.Any(t => t is < 0 or > 3)) throw new ArgumentException("lineup team must be 0..3");
        if (teams[0] is { } only && teams.All(t => t == only)) throw new ArgumentException("every seat is on the same team");
        foreach (var seat in lineup)
        {
            if (seat.Side is { } side) Check(side, 0, 9, "lineup side");
            if (seat.Waypoint is { } wp) Check(wp, 0, 7, "lineup waypoint");
        }
        var fixedStarts = lineup.Where(s => s.Waypoint is not null).Select(s => s.Waypoint!.Value).ToArray();
        if (fixedStarts.Distinct().Count() != fixedStarts.Length) throw new ArgumentException("lineup waypoints must be distinct");
        if (fixedStarts.Except(map.Starts).Any()) throw new ArgumentException("lineup waypoint is not a map start");
        int[] free = cfg.Waypoints.Concat(map.Starts).Distinct()
            .Where(wp => map.Starts.Contains(wp) && !fixedStarts.Contains(wp)).ToArray();
        int open = lineup.Count(s => s.Waypoint is null);
        if (free.Length < open) throw new ArgumentException($"Map has {free.Length + fixedStarts.Length} start waypoints for {players} seats");
        string[] names = SeatNames(lineup.Select(s => s.Bot).ToArray());
        var rng = new Random(cfg.Seed);
        long root = rng.Next();
        var rounds = new Round[cfg.Repeats];
        for (int r = 0; r < cfg.Repeats; r++)
        {
            // Rotate open seats through the free starts across repeats.
            int next = 0;
            var seats = lineup.Select((s, i) => new RoundSeat(names[i], PickSide(s, i, r), teams[i],
                s.Waypoint ?? free[(next++ + r) % open], Round.IsNativeBot(s.Bot), Round.NativeDifficulty(s.Bot))).ToArray();
            int seed = cfg.ScenarioSeed ?? rng.Next(1, int.MaxValue);
            rounds[r] = new(r + 1, seed, (int)((root + r) % int.MaxValue + 1), lineup.Select(s => s.Bot).ToArray(), seats);
        }

        int PickSide(LineupSeat seat, int seatIndex, int roundIndex)
        {
            if (seat.Side is { } explicitSide) return explicitSide;
            if (DeclaredSides is not null && DeclaredSides.TryGetValue(seat.Bot, out int[]? declared) && declared is { Length: > 0 })
                return declared[(roundIndex + seatIndex) % declared.Length];
            return cfg.Side;
        }
        if (PendingRound is { } only1)
        {
            if (!int.TryParse(only1, out int ordinal) || ordinal < 1 || ordinal > rounds.Length)
                throw new ArgumentException($"--round must be 1..{rounds.Length}");
            rounds = [rounds[ordinal - 1]];
        }
        foreach (var round in rounds) cfg.Defense?.Validate(cfg, round);
        return this with { Rounds = rounds, PendingRound = null };
    }

    internal const int MaxSeats = 8;

    /// Host seat names must differ: repeated bots become name-1, name-2, ...
    private static string[] SeatNames(string[] bots) => bots.Select((bot, i) =>
    {
        int copies = bots.Count(b => b == bot);
        if (copies == 1) return bot;
        int k = bots.Take(i).Count(b => b == bot) + 1;
        return $"{bot[..Math.Min(bot.Length, 29)]}-{k}";
    }).ToArray();

    public static MatchPlan Load(string path, string? onlyRound, bool allowExe = false,
        bool allowUnsandboxedCpp = false)
    {
        ReadOnlySpan<byte> bytes = BoundedFile.ReadAllBytes(path, 1024 * 1024);
        if (bytes.StartsWith("\uFEFF"u8)) bytes = bytes[3..];
        ArenaConfig cfg = JsonSerializer.Deserialize<ArenaConfig>(bytes, Program.Json)
            ?? throw new ArgumentException("Empty configuration");
        string basePath = Path.GetDirectoryName(Path.GetFullPath(path))!;
        if (cfg.Lobby is { } lobby) cfg = cfg with { LobbyMap = lobby.Resolve(cfg, basePath) };
        if (cfg.Scenario is { } scenario) cfg = scenario.Resolve(cfg, basePath);
        var bots = cfg.Bots?.ToDictionary(pair => pair.Key, pair => BotSpec.Parse(pair.Value), StringComparer.Ordinal)
            ?? throw new ArgumentException("Configuration must specify bots");
        return Create(cfg with { Bots = null }, bots, basePath, onlyRound, allowExe, allowUnsandboxedCpp);
    }

    // Scheduling fixtures can use placeholder paths without loading artifacts.
    internal static MatchPlan Create(ArenaConfig cfg, Dictionary<string, string> paths,
                                      string basePath, string? onlyRound) => Create(cfg,
        paths.ToDictionary(p => p.Key, p => new BotSpec("cpp", p.Value)), basePath, onlyRound, false, false,
        scheduleOnly: true);

    internal static MatchPlan Create(ArenaConfig cfg, Dictionary<string, BotSpec> bots,
                                    string basePath, string? onlyRound, bool allowExe = false, bool allowUnsandboxedCpp = false) =>
        Create(cfg, bots, basePath, onlyRound, allowExe, allowUnsandboxedCpp, scheduleOnly: false);

    private static MatchPlan Create(ArenaConfig cfg, Dictionary<string, BotSpec> bots,
                                    string basePath, string? onlyRound, bool allowExe, bool allowUnsandboxedCpp,
                                    bool scheduleOnly)
    {
        if (cfg.GameMode == "yr:cooperative" && (!cfg.Multi || cfg.FixedCount != 2))
            throw new ArgumentException("Cooperative requires two fixed AI opponents");
        if (cfg.GameMode == "yr:teamgame" && !cfg.Multi)
            throw new ArgumentException("teamgame requires lineup or players with teams");
        if (cfg.Defense is not null && (!cfg.Multi || !cfg.FullGame || cfg.GameMode is null))
            throw new ArgumentException("Defense requires explicit gameMode, full rules and multi-seat setup");
        if (cfg.FixedAi is { } fixedAi && (!cfg.Multi || !cfg.FullGame || cfg.GameMode is null ||
            fixedAi.Length is < 1 or > MaxSeats - 2 || fixedAi.Any(ai => ai is null)))
            throw new ArgumentException("fixedAi requires 1..6 entries, full rules, explicit gameMode and lineup or players");
        if (cfg.Multi && cfg.Skirmish)
            throw new ArgumentException("Use native-brutal lineup seats instead of nativeAiSide in a multi-seat match");
        if (cfg.Multi ? bots.Count is < 1 or > 32 : cfg.Skirmish ? bots.Count != 1 : bots.Count is < 2 or > 32)
            throw new ArgumentException(cfg.Multi ? "Specify 1–32 bots" : cfg.Skirmish ? "Skirmish requires exactly one bot" : "Specify 2–32 bots");
        if (cfg.Multi && cfg.Lineup?.Any(s => s is null || !Round.IsNativeBot(s.Bot) && !bots.ContainsKey(s.Bot)) == true)
            throw new ArgumentException("Every lineup seat must name a configured bot or native-{easy,medium,normal,brutal,vera}");
        var paths = new Dictionary<string, BotSpec>(StringComparer.Ordinal);
        foreach (var (key, value) in bots)
        {
            if (!BotMetadata.ValidName(key) || ((cfg.Skirmish || cfg.Multi) && Round.IsNativeBot(key)) || string.IsNullOrWhiteSpace(value.Path))
                throw new ArgumentException("Invalid bot name or path");
            value.Validate();
            if (value.Kind == "exe" && !cfg.TrustedBots && !allowExe)
                throw new ArgumentException($"Bot {key} requires trustedBots: true or --allow-exe-bots");
            if (value.Cpp && !scheduleOnly && !OperatingSystem.IsWindows() && !OperatingSystem.IsLinux())
                throw new ArgumentException("C++ bot isolation requires Linux x64 (cgroups v2) or Windows x64 (AppContainer+Job).");
            try { paths[key] = value with { Path = Path.GetFullPath(value.Path, basePath), AllowUnsandboxedCpp = allowUnsandboxedCpp }; }
            catch (Exception e) when (value.Redact && e is ArgumentException or NotSupportedException)
            { throw new ArgumentException($"Invalid bot path: {key}"); }
        }
        if (cfg.Multi ? cfg.Waypoints.Distinct().Count() != cfg.Waypoints.Length || cfg.Waypoints.Any(w => w is < 0 or > 7)
                : cfg.Waypoints is not [var p1, var p2] || p1 == p2 || p1 is < 0 or > 7 || p2 is < 0 or > 7)
            throw new ArgumentException(cfg.Multi ? "waypoints must be distinct indices 0..7" : "waypoints must be two distinct indices 0..7");
        if (cfg.Rally is not [var x, var y] || x is < 0 or > 511 || y is < 0 or > 511)
            throw new ArgumentException("rally must be two YR cell coordinates in 0..511");
        Check(cfg.Seed, 0, int.MaxValue, "seed");
        if (cfg.ScenarioSeed is { } scenarioSeed)
            Check(scenarioSeed, 1, int.MaxValue, "scenarioSeed");
        Check(cfg.Repeats, 1, 50, "repeats");
        Check(cfg.Side, 0, 9, "side");
        if (cfg.NativeAiSide is { } aiSide)
        {
            Check(aiSide, 0, 9, "nativeAiSide");
            if (!cfg.FullGame) throw new ArgumentException("Native skirmish requires rules: full");
        }
        if (cfg.Rules is not ("full" or "tactical"))
            throw new ArgumentException("rules must be full or tactical");
        if (cfg.ShortGame == true && !cfg.FullGame)
            throw new ArgumentException("shortGame requires rules: full");
        if (cfg.InitialUnits is { Length: > 0 } initial)
        {
            if (cfg.FullGame) throw new ArgumentException("initialUnits requires rules: tactical");
            if (cfg.UnitCount != 0) throw new ArgumentException("initialUnits requires unitCount: 0");
            if (cfg.GameMode is not null || cfg.Defense is not null || cfg.Lobby is not null)
                throw new ArgumentException("initialUnits is dev-only and cannot use gameMode, defense or lobby");
            foreach (var unit in initial)
            {
                if (unit is null || unit.Seat is < 0 or > MaxSeats - 1)
                    throw new ArgumentException("initialUnits seat must be 0..7");
                if (string.IsNullOrWhiteSpace(unit.Type) || unit.Type.Length > 24 ||
                    unit.Type.Any(c => c is < (char)0x21 or > (char)0x7e))
                    throw new ArgumentException("initialUnits type must be a rule object id such as HTNK or NALASR");
                if (unit.X.HasValue != unit.Y.HasValue || unit.X is < 0 or > 511 || unit.Y is < 0 or > 511)
                    throw new ArgumentException("initialUnits needs both x and y in 0..511, or neither");
                if (unit.Facing is < 0 or > 255)
                    throw new ArgumentException("initialUnits facing must be 0..255");
            }
        }
        if (cfg.Trace is not ("own" or "compact" or "none")) throw new ArgumentException("trace must be own, compact or none");
        if (cfg.TraceBot is { } own && !paths.ContainsKey(own)) throw new ArgumentException("traceBot must name a configured bot");
        Check(cfg.UnitCount, cfg.FullGame || cfg.InitialUnits is { Length: > 0 } ? 0 : 1, 10, "unitCount");
        Check(cfg.StartingCredits, 1000, 100_000, "startingCredits");
        Check(cfg.GameSpeed, 0, 6, "gameSpeed");
        Check(cfg.BotMs, 25, 2_000, "botMs");
        Check(cfg.WorkerMemoryMb, 96, 512, "workerMemoryMb");
        Check(cfg.IntervalFrames, 1, 120, "intervalFrames");
        Check(cfg.MaxOrdersPerStep, 1, 128, "maxOrdersPerStep");
        Check(cfg.LoadSeconds, 3, 300, "loadSeconds");
        if (cfg.MatchSeconds is { } matchSeconds) Check(matchSeconds, 5, 28_800, "matchSeconds");
        if (cfg.MaxFrames is { } maxFrames) Check(maxFrames, 30, 216_000, "maxFrames");
        if (cfg.MaxGameMinutes is { } minutes) Check(minutes, 1, 60, "maxGameMinutes");
        var declaredSides = new Dictionary<string, int[]?>(StringComparer.Ordinal);
        if (!scheduleOnly)
            foreach (var (key, spec) in paths)
                if (spec.Cpp) declaredSides[key] = CppBotArtifact.LoadMetadata(spec.Path).Sides;
        if (cfg.Multi)
        {
            // Seats depend on the map; RunOptions resolves them with the backend's map reader.
            if (cfg.Lineup is { Length: > MaxSeats }) throw new ArgumentException($"lineup allows at most {MaxSeats} seats");
            return new(cfg, paths, []) { PendingRound = onlyRound, DeclaredSides = declaredSides };
        }
        var rounds = new List<Round>();
        string[] names = paths.Keys.Order(StringComparer.Ordinal).ToArray();
        var rng = new Random(cfg.Seed);
        long root = rng.Next();
        if (cfg.Skirmish)
        {
            string nativeBot = Round.NativeBotForDifficulty(cfg.NativeAiDifficulty);
            for (int i = 0; i < cfg.Repeats; i++)
                Add([names[0], nativeBot]);
        }
        else
        {
            for (int i = 0; i < names.Length; i++)
            for (int j = i + 1; j < names.Length; j++)
            for (int repeat = 0; repeat < cfg.Repeats; repeat++)
            {
                int seed = Seed();
                Add([names[i], names[j]], seed);
                Add([names[j], names[i]], seed);
            }
        }
        int Seed() => cfg.ScenarioSeed ?? rng.Next(1, int.MaxValue);
        int PickSide(string bot, int seatIndex, int roundIndex) =>
            declaredSides.TryGetValue(bot, out int[]? declared) && declared is { Length: > 0 }
                ? declared[(roundIndex + seatIndex) % declared.Length]
                : cfg.Side;
        void Add(string[] pairing, int? seed = null)
        {
            int idx = rounds.Count;
            int[]? sides = !cfg.Skirmish && declaredSides.Count > 0
                ? pairing.Select((bot, seat) => PickSide(bot, seat, idx)).ToArray()
                : null;
            rounds.Add(new(idx + 1, seed ?? Seed(), (int)((root + idx) % int.MaxValue + 1), pairing, Sides: sides));
        }
        if (onlyRound is not null)
        {
            if (!int.TryParse(onlyRound, out int ordinal) || ordinal < 1 || ordinal > rounds.Count)
                throw new ArgumentException($"--round must be 1..{rounds.Count}");
            return new(cfg, paths, [rounds[ordinal - 1]]);
        }
        return new(cfg, paths, rounds.ToArray());
    }

    private static void Check(int value, int low, int high, string name)
    {
        if (value < low || value > high)
            throw new ArgumentException($"{name} must be {low}..{high}");
    }
}
