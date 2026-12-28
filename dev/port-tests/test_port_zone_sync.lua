-- luajit dev/port-tests/test_port_zone_sync.lua (kit root). No game or network.
local dir = 'addons-src/Port/port/'
local checks, failed = 0, 0
local function check(ok, label)
    checks = checks + 1
    if not ok then failed = failed + 1; print('FAIL: ' .. label) end
end

local function session()
    local z, c, p = dofile(dir .. 'zone.lua'), dofile(dir .. 'sync.lua'), dofile(dir .. 'fpx.lua')
    local s = { time = 0, flag = 0, zone = 100, sent = 0, warnings = 0 }
    local mm = {
        GetPlayer = function() return { GetIsZoning = function() return s.flag end } end,
        GetParty = function() return { GetMemberZone = function() return s.zone end } end,
    }
    AshitaCore = { GetMemoryManager = function() return mm end }
    p.clock = function() return s.time end
    p.dispatch = function() s.sent = s.sent + 1 end
    p.canSend = function() return not z.inProgress() end
    p.handlers.onSyncState = c.onSyncState
    c.handlers.onReport = function(state) if state == 'timeout' then s.warnings = s.warnings + 1 end end
    c.init(p, { setStatus = function() end }, z)
    z.handlers.onComplete = function(info) c.onZoneComplete(info, s.time) end
    function s.step(t)
        s.time = t
        z.tick(t)
        p.tick(t)
        c.tick(t)
    end
    s.step(0)
    assert(c.request('manual', 0))
    s.step(1)
    s.sync, s.z = c, z
    return s
end

for _, flag in ipairs({ 1, true }) do
    for _, delay in ipairs({ 13000, 18000 }) do
        local s = session()
        s.flag = flag
        s.step(200)
        s.step(11000)
        check(s.z.inProgress(), 'the zoning flag opens the episode')
        check(s.warnings == 0, 'an interrupted sync does not print a false timeout')
        check(not s.sync.status().retryUsed, 'zoning does not spend the one genuine retry')
        if delay > 17000 then
            s.step(16500)
            s.step(17000)
        end
        check(s.sent == 1, 'no automatic sends during the transition')
        local arrived = 200 + delay
        s.zone, s.flag = 101, 0
        s.step(arrived)
        s.step(arrived + 3100)
        s.step(arrived + 3300)
        check(s.sent == 2 and s.sync.status().counts.auto == 1, 'confirmed arrival requests one fresh sync')
        s.step(arrived + 14000)
        check(s.warnings == 1 and s.sync.status().retryUsed, 'a missing reply after arrival is still reported')
    end
end

local s = session()
s.step(10002)
check(s.warnings == 1 and s.sync.status().retryUsed, 'ordinary timeout still visible')
s.step(15200)
s.step(15400)
s.step(26000)
s.step(35000)
check(s.sent == 2 and s.warnings == 2, 'a real outage still uses just one retry')

s = session()
s.flag = 1
s.step(100)
s.step(11100)
s.sync.resetSession()
s.sync.onZoneComplete({ logout = true }, 18000)
check(not s.sync.status().want, 'logout drops interrupted work')

s = session()
s.sync.onZoneComplete({}, 5000)
s.step(11000)
s.step(11300)
check(s.sent == 2 and s.warnings == 0, 'an already pending post-zone refresh supersedes a stale timeout')
print(string.format('%d passed, %d failed', checks - failed, failed))
os.exit(failed == 0 and 0 or 1)
