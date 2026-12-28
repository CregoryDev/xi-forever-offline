-- Run with LuaJIT from the kit root. Use the add-on parser and drawing code.
local file = assert(io.open('addons-src/servermenu/servermenu.lua', 'rb'))
local source = file:read('*a')
file:close()
local first = assert(source:find('function X.skillsLine(text)', 1, true))
local last = assert(source:find('function X.foodView(slot, d)', first, true))
local X = {
    SKILL_NAMES = { [3] = 'Sword' }, SKILL_GROUPS = { { 'c', 'Combat' } },
    skillsMateKey = function() return 'active', true end,
    textW = function() return 20 end, hovered = function() return true end,
}
local function ignore() end
local labels, tips, bars, header
local env = setmetatable({
    X = X, S = { queue = { 1 } }, C = {}, U = { push = ignore, pop = ignore },
    now = function() return 5 end, button = ignore, gap = ignore, colorText = ignore,
    contentWidth = function() return 480 end, px = function(n) return n end,
    has = function(name) return name == 'ProgressBar' end,
    imgui = { SameLine = ignore, ProgressBar = function(n) bars[#bars + 1] = n end },
    tint = function(_, label) labels[#labels + 1] = label end,
    tooltip = function(text) tips[#tips + 1] = text end,
    wrapped = function(text) header = text end,
}, { __index = _G })
setfenv(assert(loadstring(source:sub(first, last - 1))), env)()

local function draw(...)
    labels, tips, bars = {}, {}, {}
    for _, line in ipairs({ ... }) do X.skillsLine(line) end
    X.skillsLine('1|end')
    X.skillsView(1, {})
end

draw('1|1|75|60|c|3.292.292.16,4.200.240', '1|1|75|60|c|2.90.100.2')
assert(labels[2] == '292 / 292' and bars[1] == 1)
assert(labels[4] == '200 / 240' and labels[6] == '90 / 100')
assert(header:find('include skill merits', 1, true))
assert(tips[1]:find('276 from job and level + 16 from merits', 1, true))
assert(not tips[2]:find('merits', 1, true))
draw('1|1|75|60|c|3.281.292.16')
assert(bars[1] == 281 / 292 and tips[1]:find('11 below', 1, true))
draw('1|1|75|60|c|3.297.292.16')
assert(bars[1] == 1 and tips[1]:find('5 above', 1, true))
draw('1|1|75|60|c|3.292.276')
assert(labels[2] == '292 / 276' and not header:find('merits', 1, true))
draw('1|0|75|60|c|3.276.276')
assert(labels[2] == 'cap 276' and #bars == 0)
draw('1|1|75|60|c|3.16.0')
assert(labels[2] == '16' and #bars == 0)
print('10 profile checks passed')
