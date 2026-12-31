-- Runtime contract harness for bridge/scripts/main.lua helper functions and write_status().
-- Usage: lua tests/harness/lua_runtime_contract_harness.lua <patched_lua_path> <status_file> <now_epoch>

local patched_lua_path = assert(arg[1], "missing patched_lua_path argument")
local status_file = assert(arg[2], "missing status_file argument")
local now_epoch = assert(tonumber(arg[3]), "missing numeric now_epoch argument")

-- UE4SS stubs
function LoopAsync() end
function ExecuteInGameThread(_fn) end
function RegisterHook() end
function RegisterLoadMapPostHook() end
function NotifyOnNewObject() end
function FindAllOf()
    return {}
end
function StaticFindObject()
    return nil
end
os.time = function()
    return now_epoch
end

dofile(patched_lua_path)

-- 1. json_escape checks
local esc = json_escape('a"b\\c\nd\re\tf\001')
assert(esc == 'a\\"b\\\\c\\nd\\re\\tf\\u0001', "json_escape mismatch: " .. tostring(esc))
assert(json_escape("") == "")

-- 2. clean_enemy_bp_name checks
local bp1 = clean_enemy_bp_name("BP_Enemy_Duollistes_C")
assert(type(bp1) == "string" and bp1 ~= "", "clean_enemy_bp_name failed for BP_Enemy_Duollistes_C")
local bp2 = clean_enemy_bp_name("BP_Boss_Renoir_C_2147482647")
assert(
    type(bp2) == "string" and bp2 ~= "",
    "clean_enemy_bp_name failed for BP_Boss_Renoir_C_2147482647"
)
assert(clean_enemy_bp_name("") == "")

-- 3. clean_level_name checks
local lvl1 = clean_level_name("/Game/Maps/Level_Main_OldLumiere_P")
assert(type(lvl1) == "string" and lvl1 ~= "", "clean_level_name failed for OldLumiere")
local lvl2 = clean_level_name("/Game/Maps/Level_MainMenu")
assert(type(lvl2) == "string" and lvl2 ~= "", "clean_level_name failed for MainMenu")

-- 4. format_enemy_summary checks
local empty_sum = format_enemy_summary({})
assert(type(empty_sum) == "string" or empty_sum == nil)
local single_sum = format_enemy_summary({ "Duollistes" })
assert(
    type(single_sum) == "string" and single_sum ~= "",
    "format_enemy_summary failed for single enemy"
)
local multi_sum = format_enemy_summary({ "Duollistes", "Alpha Gold Chevaliere" })
assert(
    type(multi_sum) == "string" and multi_sum ~= "",
    "format_enemy_summary failed for multiple enemies"
)

-- 5. write_status real JSON output with tower_trial variants (array, string, nil)
local function read_all(p)
    local fh = assert(io.open(p, "rb"))
    local data = fh:read("*a")
    fh:close()
    return data
end

write_status(
    true,
    "Duollistes",
    "Old Lumiere",
    "Entrance",
    { "Duollistes" },
    4,
    { 2, 1 },
    "Level_Main_OldLumiere",
    "Level_Main_OldLumiere_P",
    "/Game/Maps/OldLumiere"
)
local json_array_trial = read_all(status_file)
assert(
    string.find(json_array_trial, '"tower_trial": %[2, 1%]'),
    "Expected array tower_trial in: " .. json_array_trial
)

write_status(
    true,
    "Duollistes",
    "Old Lumiere",
    "Entrance",
    { "Duollistes" },
    4,
    "Stage 1",
    "Level_Main_OldLumiere",
    "Level_Main_OldLumiere_P",
    "/Game/Maps/OldLumiere"
)
local json_str_trial = read_all(status_file)
assert(
    string.find(json_str_trial, '"tower_trial": "Stage 1"'),
    "Expected string tower_trial in: " .. json_str_trial
)

write_status(
    true,
    'Duollistes "Alpha" \\ Test\nLine2',
    "Old Lumiere",
    "Entrance",
    {},
    nil,
    nil,
    "Level_Main_OldLumiere",
    "Level_Main_OldLumiere_P",
    "/Game/Maps/OldLumiere"
)
local json_nil_trial = read_all(status_file)
assert(
    string.find(json_nil_trial, '"tower_trial": null'),
    "Expected null tower_trial in: " .. json_nil_trial
)
