-- Hardware-free behavioral fixture. Run from workspace: lua test_mame_assist.lua
local files, callbacks, clock, mapped = {}, {}, 0, 'KEYCODE_F3 NOT KEYCODE_LSHIFT OR KEYCODE_F7'
local actual_open = io.open
local f = assert(actual_open('mame_assist.lua', 'rb'))
local source = f:read('a'); f:close()
local function open(path, mode)
    if mode == 'rb' and not files[path] then return nil end
    local value = files[path]
    return {
        read = function(_, max) return value:sub(1, max) end,
        write = function(_, data) files[path] = data; return true end,
        close = function() return true end,
    }
end
local function remove(path)
    if not files[path] then return false end
    files[path] = nil; return true
end
package.preload.lfs = function() return {
    currentdir = function() return '/fixture' end,
    dir = function() return pairs(files) end,
} end
-- lfs.dir yields basenames; mirror its API, snapshotting names before removal.
require('lfs').dir = function()
    local names = {}
    for path in pairs(files) do names[#names+1] = path:match('([^/]+)$') end
    local i = 0
    return function() i = i + 1; return names[i] end
end
local coin = {type = 1, enabled = true, mask = 4}
function coin:set_value(value) self.value = value end
function coin:clear_value() self.value = nil end
local machine = {
    system = {name='testrom', description='Test Game'}, sound = {attenuation=-16},
    input = {seq_to_tokens=function(_, seq) return seq end, seq_from_tokens=function(_, seq) return seq end},
    ioport = {
        token_to_input_type = function(_, name) return ({COIN1=1,UI_SOFT_RESET=2,UI_RESET_MACHINE=3})[name] end,
        type_seq = function(_, kind) return kind == 2 and mapped or 'KEYCODE_F3 KEYCODE_LSHIFT' end,
        set_type_seq = function(_, kind, _, _, seq) assert(kind == 2); mapped = seq end,
        ports = {p={tag=':A', fields={coin, coin}}},
    },
    screens = {
        [':z'] = {snapshot=function() error('Wrong screen') end},
        [':a'] = {snapshot=function(_, path) files[path] = 'fake pixels' end},
    },
}
function machine:exit() self.exit_pending = true end
local ui = {}
local emu = {
    osd_ticks_per_second = function() return 1000 end,
    osd_ticks = function() return clock end,
    pause = function() machine.paused = true end,
    unpause = function() machine.paused = false end,
    register_menu = function(handler, populate, name)
        callbacks.menu, callbacks.populate, callbacks.name = handler, populate, name
    end,
    show_menu = function(name) assert(name == callbacks.name); ui.menu_active = true end,
    register_periodic = function(tick) assert(not callbacks.tick); callbacks.tick = tick end,
    add_machine_stop_notifier = function(stop) callbacks.stop = stop end,
}
local env = setmetatable({home='private', initial_db=-16, expected_rom='testrom',
    manager={machine=machine, ui=ui}, emu=emu, io={open=open},
    os={remove=remove, rename=function(from, to) files[to]=files[from]; files[from]=nil; return true end},
}, {__index=_G})
env._G = env
local load_script = assert(load(source, 'bridge', 't', env))
load_script(); load_script() -- simulated reset must not duplicate callbacks
assert(files['private/ready'] == 'mame-assist-v1' and mapped == 'KEYCODE_F7')
local id = string.rep('a', 32)
local function tick(delta) clock = clock + delta; callbacks.tick() end
local function request(text, result)
    local name = 'private/' .. id
    files[name .. '.req'] = text .. '\n'
    tick(50)
    assert(not files[name .. '.req'] and files[name .. '.ack'] == result, text)
    files[name .. '.ack'] = nil
end
request('pause -','ok'); assert(machine.paused)
request('coin 1','not_playing')
request('resume -','ok'); assert(not machine.paused)
request('coin 1','ok'); assert(coin.value == 1); tick(100); assert(not coin.value)
request('coin 1','coin_cooldown')
request('coin 2','no_coin_input')
request('volume 0','invalid'); assert(machine.sound.attenuation == -16)
request('duck on','ok'); assert(machine.sound.attenuation == -28)
request('duck on','ok'); assert(machine.sound.attenuation == -28)
tick(1600); assert(machine.sound.attenuation == -16)
request('duck on','ok'); request('duck off','ok'); assert(machine.sound.attenuation == -16)
request('settings -','ok'); assert(ui.menu_active)
assert(not callbacks.menu(2, 'left') and callbacks.populate()[2][2] == 'Use system controls')
request('resume -','menu_open')
local lease, png = 'private/' .. id .. '.lease', '/fixture/private/' .. id .. '.png'
request('snapshot -', nil); assert(not files[png])
files[lease] = ''
request('snapshot extra','invalid'); assert(not files[png])
request('snapshot -','ok'); assert(files[png] == 'fake pixels')
files[png] = nil
machine.screens[':a'].snapshot = function(_, path) files[path] = 'partial'; error('fixture error') end
request('snapshot -','capture_failed'); assert(not files[png])
machine.screens[':a'].snapshot = function(_, path) files[path] = 'partial'; return 'fixture error' end
request('snapshot -','capture_failed'); assert(not files[png])
machine.screens[':a'].snapshot = function(_, path) files[lease] = nil; files[path] = 'late pixels' end
request('snapshot -',nil); assert(not files[png])
files[lease] = ''
machine.screens = {}
request('snapshot -','no_screen'); assert(not files[png])
request('exit -','ok'); assert(machine.exit_pending)
request('snapshot -','not_playing'); assert(not files[png])
callbacks.stop(); assert(not files['private/ready'])
print('MAME Lua bridge fixture passed')