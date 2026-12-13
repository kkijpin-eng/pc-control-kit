#!/usr/bin/lua
-- Wake-on-LAN page for an OpenWrt router. Runs as 'nobody', listens on localhost only,
-- and is published to the tailnet with `tailscale serve`, which sets the
-- Tailscale-User-Login header. Nothing in a request influences what is sent.
local nixio = require "nixio"

local PORT = 8765
local VERSION = {{version}} -- the release this program came from, filled in when it is built
-- Root's folder, made by the init script: the updater's notes are in it, and the server only reads them.
-- Its sub-folder req is the one place the server writes: the PC's request for an update, for the updater to find.
local RUN = "/var/run/pc-wake"
-- Account and addresses are kept out of the code: see site.example.lua.
local SITE = dofile("/etc/pc-wake/site.lua") -- read at start, while still root
local LOGIN = assert(SITE.login, "site.lua: login missing")
local ORIGINS = { [assert(SITE.page_origin, "site.lua: page_origin missing")] = true }
local PC_HOST = assert(SITE.pc_host, "site.lua: pc_host missing")
-- these end up in the page, a header and a command line
assert(PC_HOST:match("^[%w%.%-]+$"), "site.lua: pc_host is not a host name")
local RUSTDESK_ID = tostring(SITE.rustdesk_id or ""):gsub("%D", "")
local PC_IP = assert(SITE.pc_ip, "site.lua: pc_ip missing")
local BROADCAST = assert(SITE.broadcast, "site.lua: broadcast missing")
for _, ip in ipairs({ PC_IP, BROADCAST }) do assert(ip:match("^%d+%.%d+%.%d+%.%d+$"), "site.lua: bad address") end
local NAME = tostring(SITE.name or "my-pc"):gsub("[^%w%-]", "")
local MAC = {}
for h in tostring(SITE.mac):gmatch("%x%x") do MAC[#MAC + 1] = string.char(tonumber(h, 16)) end
MAC = table.concat(MAC)
assert(#MAC == 6, "site.lua: mac missing")

local PAGE = [==[{{include page.html}}]==]

local CSS = [==[{{include page.css}}]==]

local JS = [==[{{include app.js}}]==]

local function log(s)
	nixio.syslog("notice", "pc-wake: " .. s:gsub("[^%w%p ]", "?"):sub(1, 200))
end

local function wake()
	local s = nixio.socket("inet", "dgram")
	if not s then return false end
	s:setopt("socket", "broadcast", 1)
	local packet = string.rep("\255", 6) .. string.rep(MAC, 16)
	local ok = true
	for _ = 1, 3 do
		ok = s:sendto(packet, BROADCAST, 9) == #packet and ok
	end
	s:close()
	return ok
end

-- 'nobody' cannot ping, so poke the PC with a datagram (which makes the kernel
-- re-check it) and read the neighbour table.
local last_state = "unknown"
-- What the PC (or this page) last said before it went away: "sleep", "shutdown" or "restart".
local gone, gone_at = nil, 0

local checked_at = nil

local function pc_state()
	-- however many pages are asking, the network is looked at once a second
	if checked_at == os.time() then return last_state end
	checked_at = os.time()
	local s = nixio.socket("inet", "dgram")
	if s then
		s:sendto("x", PC_IP, 9)
		s:close()
	end
	local before = last_state
	local p = io.popen("ip -4 neigh show " .. PC_IP .. " dev br-lan 2>/dev/null")
	local out = p:read("*a")
	p:close()
	if out:find("REACHABLE") then
		last_state = "up"
	elseif out == "" or out:find("FAILED") or out:find("INCOMPLETE") then
		last_state = "down"
	end
	-- Back after being away, or still here well after the notice: the notice is old.
	if last_state == "up" and gone and (before == "down" or os.time() - gone_at > 45) then gone = nil end
	-- A restart that has taken this long did not work: the page offers Turn on again.
	if gone == "restart" and os.time() - gone_at > 180 then gone = nil end
	return last_state
end

local function send_all(c, data)
	local deadline = os.time() + 10  -- a client reading a trickle must not hold the only thread
	while #data > 0 and os.time() <= deadline do
		local n = c:send(data)
		if not n or n == 0 then return end
		data = data:sub(n + 1)
	end
end

-- The script and the style change only when this program does, so a phone keeps them and asks
-- whether its copy is still good, which spares sending them again on every load.
local function tagged(ctype, body)
	local sum = 0
	for i = 1, #body do sum = (sum * 31 + body:byte(i)) % 2147483647 end
	return { ctype = ctype, body = body, tag = '"' .. #body .. "-" .. sum .. '"' }
end

local FILES = { ["/app.css"] = tagged("text/css", CSS), ["/app.js"] = tagged("text/javascript", JS) }

local function reply(c, code, ctype, body, tag)
	send_all(c, "HTTP/1.1 " .. code .. "\r\nContent-Type: " .. ctype .. "; charset=utf-8\r\n" ..
		(code:find("^304") and "" or "Content-Length: " .. #body .. "\r\n") .. "Connection: close\r\n" ..
		(tag and "Cache-Control: private, no-cache\r\nETag: " .. tag .. "\r\n" or "Cache-Control: no-store\r\n") ..
		"Content-Security-Policy: default-src 'self'; connect-src 'self' https://" .. PC_HOST .. "; frame-ancestors 'none'; base-uri 'none'; form-action 'none'\r\n" ..
		"X-Content-Type-Options: nosniff\r\nReferrer-Policy: no-referrer\r\nCross-Origin-Resource-Policy: same-origin\r\n\r\n" .. body)
end

local function read_request(c)
	local buf, deadline = "", os.time() + 5
	while not buf:find("\r\n\r\n", 1, true) do
		if #buf > 8192 or os.time() > deadline then return nil end
		local chunk = c:recv(2048)
		if not chunk or #chunk == 0 then return nil end
		buf = buf .. chunk
	end
	local ends = buf:find("\r\n\r\n", 1, true)
	local head = buf:sub(1, ends + 1)
	local method, path = head:match("^(%u+) (%S+) HTTP/1%.[01]\r\n")
	if not method then return nil end
	local headers = {}
	for name, value in head:gmatch("\n([^:\r\n]+):[ \t]*([^\r\n]*)") do
		name = name:lower()
		headers[name] = headers[name] or {}
		table.insert(headers[name], value)
	end
	return method, path, headers, buf:sub(ends + 4)  -- and what came after the head: the start of a body
end

-- A body of exactly `length` bytes, of which `rest` came with the head; nil if it does not come whole and in time.
local function read_body(c, rest, length)
	local parts, have, deadline = { rest }, #rest, os.time() + 20
	while have < length do
		if os.time() > deadline then return nil end
		local chunk = c:recv(math.min(65536, length - have))
		if not chunk or #chunk == 0 then return nil end
		parts[#parts + 1] = chunk
		have = have + #chunk
	end
	local body = table.concat(parts)
	if #body ~= length then return nil end
	return body
end

-- The release files the PC brings along when it asks for an update, for a router that cannot reach GitHub itself, and the
-- most each may be (the same as the updater's cap_of: a test compares them). The server only keeps them in req: the updater
-- (root) moves them into its own folder before it looks at them, and then checks them exactly as it checks a download from
-- GitHub (the signature against its own keys, each file's hash against the signed list, a newer version).
local PUSHED = { ["manifest"] = 16384, ["manifest.sig"] = 1024, ["pc-wake.lua"] = 1048576, ["pc-wake.init"] = 16384,
	["pc-wake-update"] = 262144, ["release-keys.pub"] = 4096 }

local function one(headers, name)
	local v = headers[name]
	if v and #v == 1 then return v[1] end
end

local function handle(c)
	local method, path, h, rest = read_request(c)
	if not method then return end
	-- After an update the updater (on this router, so no Tailscale header) asks whether the new program is the one running.
	-- It gets the version and nothing else; a request that carries a login header is not this and is checked like any other.
	if method == "GET" and path == "/health" and h["tailscale-user-login"] == nil then
		return reply(c, "200 OK", "text/plain", "ok " .. VERSION)
	end
	local login = one(h, "tailscale-user-login")
	if login ~= LOGIN then
		log("DENIED " .. path .. " login=" .. tostring(login))
		return reply(c, "403 Forbidden", "text/plain", "Forbidden")
	end
	if path == "/wake" then
		if method ~= "POST" then
			return reply(c, "405 Method Not Allowed", "text/plain", "Use POST")
		end
		if not ORIGINS[one(h, "origin") or ""] or one(h, "x-pc-control") ~= "1" then
			log("DENIED /wake bad origin")
			return reply(c, "403 Forbidden", "text/plain", "Forbidden")
		end
		log("WAKE by " .. login)
		gone = nil
		if wake() then
			return reply(c, "200 OK", "text/plain", "Wake signal sent")
		end
		return reply(c, "500 Internal Server Error", "text/plain", "Could not send wake signal")
	end
	local told = path:match("^/power/(%a+)$")
	if told == "sleep" or told == "shutdown" or told == "restart" or told == "on" then
		local origin = one(h, "origin")
		if method ~= "POST" or one(h, "x-pc-control") ~= "1" or (origin and not ORIGINS[origin]) then
			log("DENIED " .. path)
			return reply(c, "403 Forbidden", "text/plain", "Forbidden")
		end
		gone, gone_at = told ~= "on" and told or nil, os.time()
		return reply(c, "200 OK", "text/plain", "Noted")
	end
	-- One of the release's files, from the PC (a page never sends one: it would carry an Origin).
	local pushed = path:match("^/release/([%w%.%-]+)$")
	if pushed then
		local cap, size = PUSHED[pushed], one(h, "content-length")
		if method ~= "POST" or one(h, "x-pc-control") ~= "1" or h["origin"] or not cap or h["transfer-encoding"] then
			log("DENIED " .. path)
			return reply(c, "403 Forbidden", "text/plain", "Forbidden")
		end
		local length = size and size:match("^%d+$") and tonumber(size)
		if not length or length < 1 or length > cap then
			return reply(c, "413 Payload Too Large", "text/plain", "Not that size")
		end
		local body = read_body(c, rest, length)
		if not body then
			return reply(c, "400 Bad Request", "text/plain", "It did not all arrive")
		end
		local name = RUN .. "/req/" .. pushed
		local f = io.open(name .. ".part", "wb")
		local written = f and f:write(body)
		if f then f:close() end
		if not written or not os.rename(name .. ".part", name) then
			os.remove(name .. ".part")
			log("could not keep " .. pushed)
			return reply(c, "500 Internal Server Error", "text/plain", "Could not keep it")
		end
		return reply(c, "200 OK", "text/plain", "Kept")
	end
	-- The PC says it has updated, or its owner has tapped Update now. All this does is leave a file for the updater, which
	-- decides everything else itself (what to look for, where, whether it is newer): nothing in the request goes anywhere.
	if path == "/update" then
		local origin = one(h, "origin")
		if method ~= "POST" or one(h, "x-pc-control") ~= "1" or (origin and not ORIGINS[origin]) then
			log("DENIED " .. path)
			return reply(c, "403 Forbidden", "text/plain", "Forbidden")
		end
		local f = io.open(RUN .. "/req/check", "w")
		local written = f and f:write("1")
		if f then f:close() end
		if not written then
			log("could not leave the update request")
			return reply(c, "500 Internal Server Error", "text/plain", "Could not ask")
		end
		return reply(c, "200 OK", "text/plain", "Asked")
	end
	if method ~= "GET" then
		return reply(c, "405 Method Not Allowed", "text/plain", "Method not allowed")
	end
	if path == "/" then return reply(c, "200 OK", "text/html", PAGE) end
	local file = FILES[path]
	if file then
		if one(h, "if-none-match") == file.tag then
			return reply(c, "304 Not Modified", file.ctype, "", file.tag)
		end
		return reply(c, "200 OK", file.ctype, file.body, file.tag)
	end
	if path == "/status" then
		local state = pc_state()
		return reply(c, "200 OK", "text/plain", gone and state .. " " .. gone or state)
	end
	if path == "/update-status" then
		-- what the updater (root) last wrote: one line of JSON of its own making. It is passed on only if it has the plain
		-- shape it should (letters, digits, spaces and a little punctuation, no markup), so a damaged file cannot put anything in the page.
		local f = io.open(RUN .. "/update-status", "r")
		local line = f and f:read(400) or ""
		if f then f:close() end
		line = line:match("^([^\r\n]*)") or ""
		local update = line:match("^{[%w \",:%./%-']*}$") and line or "null"
		return reply(c, "200 OK", "application/json", '{"version":"' .. VERSION .. '","update":' .. update .. "}")
	end
	return reply(c, "404 Not Found", "text/plain", "Not found")
end

local server = assert(nixio.socket("inet", "stream"))
server:setopt("socket", "reuseaddr", 1)
assert(server:bind("127.0.0.1", PORT))
assert(server:listen(8))
if nixio.getuid() == 0 then
	assert(nixio.setgid("nogroup"))
	assert(nixio.setuid("nobody"))
end

while true do
	local c = server:accept()
	if c then
		if c:setopt("socket", "rcvtimeo", 5) and c:setopt("socket", "sndtimeo", 5) then
			local ok, err = pcall(handle, c)
			if not ok then log("error " .. tostring(err)) end
		else
			log("no socket timeout")  -- without one a silent client would block everyone
		end
		c:close()
	end
end
