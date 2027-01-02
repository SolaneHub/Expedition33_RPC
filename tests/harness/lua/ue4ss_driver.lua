-- Minimal UE4SS runtime stub for end-to-end testing of bridge/scripts/main.lua.
-- Usage: lua tests/harness/ue4ss_driver.lua <main_lua_path> <temp_dir> <base_epoch> <path_sep>

local main_lua_path = assert(arg[1], "missing main_lua_path argument")
local target_temp = assert(arg[2], "missing temp_dir argument")
local fake_time = assert(tonumber(arg[3]), "missing numeric base_epoch argument")
local path_sep = assert(arg[4], "missing path_sep argument")

local win_status_path = target_temp .. "\\expedition33_status.json"
local real_status_path = target_temp .. path_sep .. "expedition33_status.json"
local win_tmp_path = win_status_path .. ".tmp"
local real_tmp_path = real_status_path .. ".tmp"

local function remap_path(p)
    if p == win_status_path then
        return real_status_path
    end
    if p == win_tmp_path then
        return real_tmp_path
    end
    return p
end

local real_getenv = os.getenv
local real_io_open = io.open
local real_os_rename = os.rename
local real_os_remove = os.remove

os.time = function()
    return fake_time
end
os.getenv = function(name)
    if name == "TEMP" then
        return target_temp
    end
    return real_getenv(name)
end
io.open = function(path, mode)
    return real_io_open(remap_path(path), mode)
end
os.rename = function(src, dst)
    return real_os_rename(remap_path(src), remap_path(dst))
end
os.remove = function(path)
    return real_os_remove(remap_path(path))
end

-- Mutable simulated game state driven via stdin
local sim = {
    level_name = "Level_Main_OldLumiere",
    enemies = {},
}

local function make_enemy(bp_class_name, char_name)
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
            return #sim.enemies
        end,
    }, {
        __index = function(_, k)
            if type(k) == "number" then
                return sim.enemies[k]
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
                return sim.level_name
            end,
        }
    end,
}

local loop_callback = nil
local load_map_hook = nil
local registered_hooks = {}

function LoopAsync(_interval_ms, fn)
    loop_callback = fn
end

function ExecuteInGameThread(fn)
    if type(fn) == "function" then
        fn()
    end
end

function RegisterHook(name, fn)
    registered_hooks[name] = fn
end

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

-- Load and execute the real bridge/scripts/main.lua
dofile(main_lua_path)
assert(type(loop_callback) == "function", "LoopAsync callback not registered")
assert(type(load_map_hook) == "function", "RegisterLoadMapPostHook callback not registered")

-- Signal initial state written
io.write("READY\n")
io.flush()

for line in io.lines() do
    fake_time = fake_time + 1
    if line == "quit" then
        break
    elseif line == "explore_tick" then
        loop_callback()
    elseif line == "checkpoint_update" then
        sim.enemies = {}
        loop_callback()
    elseif line == "combat_duollistes" then
        sim.enemies = { make_enemy("BP_Boss_Duollistes_C_2147482647", "Duollistes") }
        loop_callback()
    elseif line == "combat_multi_enemy" then
        sim.enemies = {
            make_enemy("BP_Enemy_Battle_Lancer_C_1001", "Lancer"),
            make_enemy("BP_Enemy_Battle_Lancer_C_1002", "Lancer"),
            make_enemy("BP_Enemy_Battle_ChromaticBoucheclier_C_1003", "Chromatic Boucheclier"),
        }
        loop_callback()
    elseif line == "enter_endless_tower_trial" then
        sim.enemies = {}
        sim.level_name = "Level_EndlessTower"
        load_map_hook(nil, world_obj)
        loop_callback()
        sim.enemies = {
            make_enemy("BP_Boss_Lampmaster_C_2001", "Lampmaster"),
            make_enemy("BP_Boss_Creation_C_2002", "Creation"),
            make_enemy("BP_Boss_ChromaticClairObscur_C_2003", "Chromatic Clair Obscur"),
        }
        loop_callback()
    elseif line == "leave_combat" then
        sim.enemies = {}
        loop_callback()
    elseif line == "change_map_menu" then
        sim.enemies = {}
        sim.level_name = "Level_MainMenu"
        load_map_hook(nil, world_obj)
    elseif line == "change_map_zone" then
        sim.enemies = {}
        sim.level_name = "Level_Sirene_Main_V2"
        load_map_hook(nil, world_obj)
    else
        error("Unknown driver command: " .. tostring(line))
    end
    io.write("OK\n")
    io.flush()
end
