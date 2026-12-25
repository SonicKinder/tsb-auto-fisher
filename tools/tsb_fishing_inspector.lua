--[[
    TSB Fishing Inspector (diagnostic only -- it does NOT automate anything)

    HOW TO USE
      1. Join The Strongest Battlegrounds, walk to the fishing spot, equip the rod.
      2. Execute this script.
      3. A toast appears for 30 seconds: during that time, fish normally
         (cast, wait for a bite, do the reel minigame, catch a fish).
      4. When it finishes, the report is copied to your clipboard and saved to
         the executor workspace as "tsb_fishing_dump.txt".
      5. Paste the report back to me.

    If nothing was copied, open your executor console and copy everything
    between the "TSB FISHING DUMP" markers.
]]

local Players = game:GetService("Players")
local ReplicatedStorage = game:GetService("ReplicatedStorage")
local Workspace = game:GetService("Workspace")

local lp = Players.LocalPlayer
local out = {}
local function add(s)
    out[#out + 1] = s
end

local function path(inst)
    if not inst then
        return "nil"
    end
    local ok, p = pcall(function()
        return inst:GetFullName()
    end)
    return ok and p or inst.Name
end

local function attrsOf(inst)
    local parts = {}
    local ok = pcall(function()
        for k, v in pairs(inst:GetAttributes()) do
            parts[#parts + 1] = tostring(k) .. "=" .. tostring(v)
        end
    end)
    if ok and #parts > 0 then
        return " attrs{" .. table.concat(parts, ", ") .. "}"
    end
    return ""
end

local KEYWORDS = {
    "fish", "rod", "reel", "bobber", "cast", "hook", "bite",
    "bait", "angler", "tackle", "pond", "sleigh", "santa",
}

local function matchedKeyword(name)
    if type(name) ~= "string" then
        return nil
    end
    local n = name:lower()
    for _, kw in ipairs(KEYWORDS) do
        if n:find(kw, 1, true) then
            return kw
        end
    end
    return nil
end

-- =========================================================================
-- 0. Header
-- =========================================================================
local execName = "unknown/studio"
if type(identifyexecutor) == "function" then
    local ok, n = pcall(identifyexecutor)
    if ok and n then
        execName = tostring(n)
    end
end
add(("PLACE %d  JOB %s  EXECUTOR %s"):format(game.PlaceId, tostring(game.JobId), execName))

-- =========================================================================
-- 1. Player / character / tools
-- =========================================================================
for k, v in pairs(lp:GetAttributes()) do
    add(("PLAYER ATTR %s = %s"):format(tostring(k), tostring(v)))
end

local char = lp.Character
if char then
    add("CHARACTER " .. char.Name)
    for _, d in ipairs(char:GetChildren()) do
        if d:IsA("Tool") then
            add("  EQUIPPED TOOL (char child): " .. d.Name .. attrsOf(d))
        end
    end
    local hum = char:FindFirstChildOfClass("Humanoid")
    if hum then
        for _, t in ipairs(hum:GetChildren()) do
            if t:IsA("Tool") then
                add("  EQUIPPED TOOL (humanoid child): " .. t.Name .. attrsOf(t))
            end
        end
    end
end

local backpack = lp:FindFirstChildOfClass("Backpack")
if backpack then
    for _, t in ipairs(backpack:GetChildren()) do
        add(("  BACKPACK: %s %s%s"):format(t.ClassName, t.Name, attrsOf(t)))
    end
end

-- =========================================================================
-- 2. Workspace: prompts, click detectors, keyword objects
-- =========================================================================
local ws = Workspace:GetDescendants()
add(("WORKSPACE DESCENDANTS: %d"):format(#ws))

local prompts, detectors, kwHits = 0, 0, 0
for _, d in ipairs(ws) do
    if d:IsA("ProximityPrompt") then
        prompts = prompts + 1
        if prompts <= 60 then
            add(("PROMPT | %s | Action=%q Object=%q Enabled=%s Hold=%.2f MaxDist=%.1f NeedsLOS=%s | parent=%s%s"):format(
                d.Name, tostring(d.ActionText), tostring(d.ObjectText), tostring(d.Enabled),
                d.HoldDuration, d.MaxActivationDistance, tostring(d.RequiresLineOfSight),
                path(d.Parent), attrsOf(d)))
        end
    elseif d:IsA("ClickDetector") then
        detectors = detectors + 1
        if detectors <= 40 then
            add(("CLICKDETECTOR | %s | parent=%s%s"):format(d.Name, path(d.Parent), attrsOf(d)))
        end
    end
end
add(("PROMPT COUNT: %d   CLICKDETECTOR COUNT: %d"):format(prompts, detectors))

-- Only log the top-most instance of a keyword chain so a whole "FishingRod"
-- model doesn't flood the report with every part inside it.
for _, d in ipairs(ws) do
    local kw = matchedKeyword(d.Name)
    if kw and not (d.Parent and matchedKeyword(d.Parent.Name)) then
        if kwHits < 90 then
            kwHits = kwHits + 1
            add(("KEYWORD(%s) %s [%s] parent=%s%s"):format(kw, d.Name, d.ClassName, path(d.Parent), attrsOf(d)))
        end
    end
end
add(("KEYWORD OBJECTS LOGGED: %d"):format(kwHits))

-- =========================================================================
-- 3. PlayerGui: visible text / buttons
-- =========================================================================
local function isShown(d)
    local cur = d
    local depth = 0
    while cur and depth < 12 do
        depth = depth + 1
        if cur:IsA("GuiObject") and not cur.Visible then
            return false
        end
        if cur:IsA("LayerCollector") and not cur.Enabled then
            return false
        end
        if cur == lp.PlayerGui then
            break
        end
        cur = cur.Parent
    end
    return true
end

local guiLines = 0
local playerGui = lp:FindFirstChild("PlayerGui")
if playerGui then
    for _, g in ipairs(playerGui:GetChildren()) do
        if g:IsA("LayerCollector") or g:IsA("ScreenGui") then
            if guiLines < 260 then
                add(("GUI %s [%s] Enabled=%s"):format(g.Name, g.ClassName, tostring(g.Enabled)))
            end
            for _, d in ipairs(g:GetDescendants()) do
                if guiLines >= 260 then
                    break
                end
                local isText = d:IsA("TextLabel") or d:IsA("TextButton") or d:IsA("TextBox")
                local isButton = d:IsA("TextButton") or d:IsA("ImageButton")
                if (isText or isButton) and isShown(d) then
                    local txt = ""
                    if isText then
                        local ok, t = pcall(function()
                            return d.Text
                        end)
                        if ok and type(t) == "string" then
                            txt = t:gsub("\n", " | ")
                        end
                    end
                    if txt ~= "" or isButton then
                        guiLines = guiLines + 1
                        add(("  %s %s | text=%q | path=%s"):format(d.ClassName, d.Name, txt, path(d)))
                    end
                end
            end
        end
    end
end
add(("VISIBLE GUI ELEMENTS LOGGED: %d"):format(guiLines))

-- CoreGui names (some executors put their UI there; games can add things there too)
pcall(function()
    local names = {}
    for _, c in ipairs(game:GetService("CoreGui"):GetChildren()) do
        names[#names + 1] = c.Name
    end
    add("COREGUI CHILDREN: " .. table.concat(names, ", "))
end)

-- =========================================================================
-- 4. ReplicatedStorage: remotes + keyword instances
-- =========================================================================
local remoteCount, rsKw = 0, 0
for _, d in ipairs(ReplicatedStorage:GetDescendants()) do
    if d:IsA("RemoteEvent") or d:IsA("UnreliableRemoteEvent") or d:IsA("RemoteFunction") then
        remoteCount = remoteCount + 1
        if remoteCount <= 160 then
            add(("REMOTE [%s] %s"):format(d.ClassName, path(d)))
        end
    elseif matchedKeyword(d.Name) and rsKw < 40 then
        rsKw = rsKw + 1
        add(("RS KEYWORD %s [%s] path=%s%s"):format(d.Name, d.ClassName, path(d), attrsOf(d)))
    end
end
add(("REMOTE COUNT: %d"):format(remoteCount))

-- =========================================================================
-- 5. Watch mode: log new instances for 30 seconds while you fish
-- =========================================================================
local WATCH_SECONDS = 30
local MAX_NEW = 160
local newCount = 0

local noiseClasses = {}
for _, cn in ipairs({
    "Sound", "SoundGroup", "Animation", "AnimationTrack", "ParticleEmitter", "Beam", "Trail",
    "Attachment", "Motor6D", "Motor", "Weld", "WeldConstraint", "HingeConstraint",
    "BallSocketConstraint", "Rod", "Spring", "Vector3Value", "Vector2Value", "CFrameValue",
    "Color3Value", "NumberValue", "BrickColorValue", "RayValue", "ObjectValue", "Folder",
    "Explosion", "Highlight", "SelectionBox", "SelectionSphere", "PointLight", "SpotLight",
    "SurfaceLight", "Atmosphere", "PostEffect", "Sky", "Camera",
}) do
    noiseClasses[cn] = true
end

-- Toast so you know the watch window is active
pcall(function()
    local parent = lp:WaitForChild("PlayerGui")
    if type(gethui) == "function" then
        local ok, h = pcall(gethui)
        if ok and h then
            parent = h
        end
    end
    local sg = Instance.new("ScreenGui")
    sg.Name = "FishInspectorToast"
    sg.DisplayOrder = 999999
    sg.IgnoreGuiInset = true
    sg.Parent = parent
    local lbl = Instance.new("TextLabel")
    lbl.Size = UDim2.fromOffset(420, 40)
    lbl.Position = UDim2.new(0.5, -210, 0, 14)
    lbl.BackgroundColor3 = Color3.fromRGB(15, 15, 15)
    lbl.BackgroundTransparency = 0.1
    lbl.TextColor3 = Color3.fromRGB(120, 255, 140)
    lbl.Font = Enum.Font.GothamBold
    lbl.TextSize = 18
    lbl.Text = "Fish Inspector watching -- FISH NOW! (30s)"
    lbl.Parent = sg
    task.delay(WATCH_SECONDS, function()
        sg:Destroy()
    end)
end)

local conns = {}
local function watch(container, label)
    if not container then
        return
    end
    local ok, c = pcall(function()
        return container.DescendantAdded:Connect(function(d)
            if newCount >= MAX_NEW then
                return
            end
            local okName, instanceName = pcall(function()
                return d.Name
            end)
            if not okName then
                return
            end
            if instanceName == "FishInspectorToast" then
                return
            end
            if noiseClasses[d.ClassName] then
                return
            end
            newCount = newCount + 1
            add(("NEW[%s] %s [%s] parent=%s%s"):format(label, instanceName, d.ClassName, path(d.Parent), attrsOf(d)))
        end)
    end)
    if ok and c then
        conns[#conns + 1] = c
    end
end

watch(lp:FindFirstChild("PlayerGui"), "PlayerGui")
watch(Workspace, "Workspace")
watch(ReplicatedStorage, "ReplicatedStorage")

task.wait(WATCH_SECONDS)

for _, c in ipairs(conns) do
    pcall(function()
        c:Disconnect()
    end)
end
add(("NEW INSTANCES LOGGED DURING %ds WATCH: %d"):format(WATCH_SECONDS, newCount))
add(("TOTAL LINES: %d"):format(#out + 1))

-- =========================================================================
-- 6. Output
-- =========================================================================
local text = table.concat(out, "\n")

local copied = false
if type(setclipboard) == "function" then
    copied = pcall(setclipboard, text)
end
local saved = false
if type(writefile) == "function" then
    saved = pcall(writefile, "tsb_fishing_dump.txt", text)
end

print("========== TSB FISHING DUMP ==========")
print(text)
print("========== END TSB FISHING DUMP ==========")
print(("copied_to_clipboard=%s saved_to_workspace_file=%s"):format(tostring(copied), tostring(saved)))
