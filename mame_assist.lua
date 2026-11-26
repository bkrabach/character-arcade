-- MAME 0.254 cabinet-owned autoboot. Fixed verbs only; no eval, OS input or network.
-- All file accesses use the per-launch relative directory prepended by Cabinet.
local machine = manager.machine
if machine.system.name ~= expected_rom then return end
local lfs = require('lfs')
local snapshot_home = lfs.currentdir() .. '/' .. home
local ticks_per_second = emu.osd_ticks_per_second()
local next_poll, restore_at, coin, coin_ready_at = 0, nil, nil, 0
local menu_name = 'Cabinet game settings'
-- Autoboot also runs on soft reset. Don't register duplicate callbacks.
if _G.cabinet_assist_session then return end
local session = {}

-- Default MAME uses plain F3 for soft reset. Only replace the F3 binding in
-- this process, preserving other bindings and never editing a profile file.
for _, token in ipairs({'UI_SOFT_RESET', 'UI_RESET_MACHINE'}) do
    local input_type = machine.ioport:token_to_input_type(token)
    local mapped = machine.input:seq_to_tokens(machine.ioport:type_seq(input_type, 0, 'standard'))
    local kept = {}
    for part in (mapped .. ' OR '):gmatch('(.-) OR ') do
        local has_f3 = (' ' .. part .. ' '):find(' KEYCODE_F3 ', 1, true)
        local modified = part:find('KEYCODE_LSHIFT', 1, true) or part:find('KEYCODE_RSHIFT', 1, true)
        if not has_f3 or (modified and not part:find('NOT', 1, true)) then kept[#kept+1] = part end
    end
    local safe = table.concat(kept, ' OR ')
    if safe ~= mapped then
        machine.ioport:set_type_seq(input_type, 0, 'standard', machine.input:seq_from_tokens(safe))
    end
end

local function write(name, value)
    local tmp, final = home .. '/' .. name .. '.tmp', home .. '/' .. name
    local f = io.open(tmp, 'wb')
    if not f then return false end
    local ok = f:write(value)
    local closed = f:close()
    if ok and closed and os.rename(tmp, final) then return true end
    os.remove(tmp)
    return false
end

local function volume(db)
    machine.sound.attenuation = db
    return machine.sound.attenuation == db
end
-- The isolated MAME profile may have loaded an older mixer setting at boot.
if not volume(initial_db) then return end

-- Volume belongs to system controls, never to this emulator menu.
emu.register_menu(function() return false end, function()
    return {
        {'Game', machine.system.description, 'off'},
        {'Volume', 'Use system controls', 'off'},
    }
end, menu_name)

local function perform(verb, arg, id, now)
    if verb == 'pause' then
        emu.pause()
        return machine.paused and 'ok' or 'unconfirmed'
    elseif verb == 'resume' then
        if manager.ui.menu_active then return 'menu_open' end
        emu.unpause()
        return not machine.paused and 'ok' or 'unconfirmed'
    elseif verb == 'exit' then
        machine:exit()
        return machine.exit_pending and 'ok' or 'unconfirmed'
    elseif verb == 'settings' then
        if manager.ui.menu_active then return 'menu_open' end
        emu.show_menu(menu_name)
        return manager.ui.menu_active and 'ok' or 'unconfirmed'
    elseif verb == 'duck' then
        if arg == 'off' then
            if not restore_at then return 'ok' end
            if not volume(initial_db) then return 'unconfirmed' end
            restore_at = nil
        elseif arg == 'on' then
            if not volume(math.floor((initial_db + 32) * 0.28 + 0.5) - 32) then return 'unconfirmed' end
            restore_at = now + 1.5 * ticks_per_second
        else return 'invalid' end
        return 'ok'
    elseif verb == 'snapshot' then
        if arg ~= '-' then return 'invalid' end
        if machine.exit_pending then return 'not_playing' end
        local chosen
        local first_tag
        for tag, screen in pairs(machine.screens) do
            if not first_tag or tag < first_tag then chosen, first_tag = screen, tag end
        end
        if not chosen then return 'no_screen' end
        -- MAME 0.254 treats this absolute path verbatim, outside snapdirectory.
        -- It may return nil even if encoding fails; the caller validates bytes.
        local path = snapshot_home .. '/' .. id .. '.png'
        local ok, err = pcall(function() return chosen:snapshot(path) end)
        if ok and err == nil then return 'ok' end
        os.remove(path)
        return 'capture_failed'
    elseif verb == 'coin' then
        if machine.paused or manager.ui.menu_active or coin then return 'not_playing' end
        if now < coin_ready_at then return 'coin_cooldown' end
        local slot = tonumber(arg)
        if not slot or slot < 1 or slot > 4 or slot % 1 ~= 0 then return 'invalid' end
        local type_id = machine.ioport:token_to_input_type('COIN' .. slot)
        local chosen, tag, mask
        for _, port in pairs(machine.ioport.ports) do
            for _, field in pairs(port.fields) do
                if field.type == type_id and field.enabled and not field.toggle and not field.is_analog then
                    if chosen and (tag ~= port.tag or mask ~= field.mask) then return 'ambiguous_coin' end
                    chosen, tag, mask = field, port.tag, field.mask
                end
            end
        end
        if not chosen then return 'no_coin_input' end
        -- Emulated input only. Release after a single pulse even if manually paused.
        coin = {field = chosen, until_tick = now + 0.065 * ticks_per_second}
        chosen:set_value(1)
        return 'ok'
    end
    return 'invalid'
end

local function snapshot_leased(id)
    local file = io.open(home .. '/' .. id .. '.lease', 'rb')
    if not file then return false end
    file:close()
    return true
end

local function tick()
    local now = emu.osd_ticks()
    if now < next_poll then return end
    next_poll = now + ticks_per_second / 25
    if coin and now >= coin.until_tick then
        coin.field:clear_value()
        coin = nil
        coin_ready_at = now + 0.065 * ticks_per_second
    end
    if restore_at and now >= restore_at and volume(initial_db) then restore_at = nil end
    for name in lfs.dir(home) do
        local id = name:match('^([0-9a-f]+)%.req$')
        if id and #id == 32 then
            local path = home .. '/' .. name
            local file = io.open(path, 'rb')
            if not file then return end
            local request = file:read(65)
            file:close()
            -- Removing this ID is the claim. Never act on a canceled request.
            if not os.remove(path) or not request or #request > 64 then return end
            local verb, arg = request:match('^([a-z]+) ([%w%-]+)\n$')
            if not verb then return end
            if verb == 'snapshot' and not snapshot_leased(id) then return end
            local ok, result = pcall(perform, verb, arg, id, now)
            write(id .. '.ack', ok and result or 'unconfirmed')
            -- If the caller timed out after the request was claimed, clean
            -- outputs even if they appeared after the caller's own unlink.
            if verb == 'snapshot' and not snapshot_leased(id) then
                os.remove(snapshot_home .. '/' .. id .. '.png')
                os.remove(home .. '/' .. id .. '.ack')
            end
            return
        end
    end
end

-- Unlike emulated-time timers, periodic still runs while manually paused.
emu.register_periodic(function()
    if _G.cabinet_assist_session == session then tick() end
end)
-- Retain the subscription handle; MAME releases unreferenced subscriptions.
session.stop = emu.add_machine_stop_notifier(function()
    if _G.cabinet_assist_session == session then
        _G.cabinet_assist_session = nil
        os.remove(home .. '/ready')
    end
end)
_G.cabinet_assist_session = session
write('ready', 'mame-assist-v1')