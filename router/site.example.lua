-- setup.sh writes this to /etc/pc-wake/site.lua on the router (chmod 600).
return {
	login = "you@example.com",          -- the one Tailscale login allowed in
	page_origin = "https://your-router.your-tailnet.ts.net:8765",
	pc_host = "your-pc.your-tailnet.ts.net",
	mac = "00:11:22:33:44:55",          -- the PC's network card
	pc_ip = "192.0.2.10",               -- the PC's address on the router's network
	broadcast = "192.0.2.255",
	name = "my-pc",                     -- shown at the top of the page
	rustdesk_id = "",                   -- shown on the page (optional)
}
