-- Tick lifecycle harness for bridge/scripts/main.lua LoopAsync and atomic rename fallback.
-- Usage: lua tests/harness/lua_tick_lifecycle_harness.lua <patched_lua> <status_file> <tmp_status_file> <base_ts> <tick1> <tick2> <tick3> <tick4> <tick5>

local patched_lua_path = assert(arg[1], "missing patched_lua_path argument")
local expected_status_path = assert(arg[2], "missing expected_status_path argument")
local expected_tmp_path = assert(arg[3], "missing expected_tmp_path argument")
local current_time = assert(tonumber(arg[4]), "missing numeric base_ts argument")
local tick1_path = assert(arg[5], "missing tick1_path argument")
local tick2_path = assert(arg[6], "missing tick2_path argument")
local tick3_path = assert(arg[7], "missing tick3_path argument")
local tick4_path = assert(arg[8], "missing tick4_path argument")
local tick5_path = assert(arg[9], "missing tick5_path argument")

os.time = function()
    return current_time
end

local real_io_open = io.open
local real_os_rename = os.rename
local fail_direct_status_open = false
local tmp_open_count = 0
local rename_count = 0

io.open = function(path, mode)
    if fail_direct_status_open and path == expected_status_path and mode == "wb" then
        return nil, "simulated sharing violation"
    end
    if fail_direct_status_open and path == expected_tmp_path and mode == "wb" then
        tmp_open_count = tmp_open_count + 1
    end
    return real_io_open(path, mode)
end

os.rename = function(src, dst)
    if fail_direct_status_open and src == expected_tmp_path and dst == expected_status_path then
        rename_count = rename_count + 1
    end
    return real_os_rename(src, dst)
end

local state = {
    level_name = "Level_Main_OldLumiere",
    enemies = {},
}

local function make_enemy(bp_class_name, char_name, wrapped)
    local actor = {
        IsValid = function()
            return true
        end,
        GetClass = function()
            return {
                IsValid = function()
                    return true
                end,
                GetFName = function()
                    return {
                        ToString = function()
                            return bp_class_name
                        end,
                    }
                end,
            }
        end,
        GetFName = function()
            return {
                ToString = function()
                    return bp_class_name .. "_0"
                end,
            }
        end,
    }
    if char_name ~= nil then
        actor.CharacterName = {
            ToString = function()
                return char_name
            end,
        }
    end
    if wrapped then
        return {
            get = function()
                return actor
            end,
        }
    end
    return actor
end

local battle_manager = {
    IsValid = function()
        return true
    end,
    Enemies = setmetatable({
        IsValid = function()
            return true
        end,
        GetArrayNum = function()
            return #state.enemies
        end,
    }, {
        __index = function(_, k)
            if type(k) == "number" then
                return state.enemies[k]
            end
            return nil
        end,
    }),
}

local world_obj = {
    IsValid = function()
        return true
    end,
}

local game_instance = {
    IsValid = function()
        return true
    end,
    GetWorld = function()
        return world_obj
    end,
}

local gameplay_statics = {
    IsValid = function()
        return true
    end,
    GetCurrentLevelName = function(_, _world, _stripped)
        return {
            ToString = function()
                return state.level_name
            end,
        }
    end,
}

local loop_callback = nil
local loop_interval = nil
local load_map_hook = nil

function LoopAsync(interval_ms, fn)
    loop_interval = interval_ms
    loop_callback = fn
end

function ExecuteInGameThread(fn)
    if type(fn) == "function" then
        fn()
    end
end

function RegisterHook() end

function RegisterLoadMapPostHook(fn)
    load_map_hook = fn
end

function NotifyOnNewObject() end

function FindAllOf()
    return {}
end

function FindFirstOf(class_name)
    if class_name == "GameInstance" then
        return game_instance
    end
    if class_name == "AC_jRPG_BattleManager_C" then
        return battle_manager
    end
    return nil
end

function StaticFindObject(object_path)
    if object_path == "/Script/Engine.Default__GameplayStatics" then
        return gameplay_statics
    end
    return nil
end

dofile(patched_lua_path)

assert(loop_interval == 1000, "Expected LoopAsync interval 1000, got " .. tostring(loop_interval))
assert(type(loop_callback) == "function", "LoopAsync callback was not captured")
assert(type(load_map_hook) == "function", "RegisterLoadMapPostHook callback was not captured")

local function snapshot_status(dest_path)
    local src = assert(real_io_open(expected_status_path, "rb"))
    local data = src:read("*a")
    src:close()
    local dst = assert(real_io_open(dest_path, "wb"))
    dst:write(data)
    dst:close()
end

-- Tick 1: exploration in Level_Main_OldLumiere
loop_callback()
snapshot_status(tick1_path)

-- Tick 2: enter combat with boss/enemy actors
state.enemies = {
    make_enemy("BP_Boss_Duollistes_C_2147482647", "Duollistes", true),
    make_enemy("BP_Enemy_Chromatic_Chevaliere_C", nil, false),
}
loop_callback()
snapshot_status(tick2_path)

-- Tick 3: active combat heartbeat with advancing os.time()
current_time = current_time + 2
loop_callback()
snapshot_status(tick3_path)

-- Tick 4: exit combat cleanly
state.enemies = {}
current_time = current_time + 1
loop_callback()
snapshot_status(tick4_path)

-- Scenario 5: direct io.open failure -> tmp_path + os.rename fallback
current_time = current_time + 1
fail_direct_status_open = true
loop_callback()
fail_direct_status_open = false
assert(tmp_open_count == 1, "Expected tmp_path fallback open once, got " .. tostring(tmp_open_count))
assert(rename_count == 1, "Expected os.rename fallback once, got " .. tostring(rename_count))
local leftover_tmp = real_io_open(expected_tmp_path, "rb")
assert(leftover_tmp == nil, "Expected tmp_path to be renamed away")
snapshot_status(tick5_path)
