#!/usr/bin/env bash
#
# Manual OAuth test runbook for deployed MCP server infrastructure.
#
# Verifies TEST-03 (shared-secret regression), TEST-04 (full OAuth flow),
# and TEST-05 (ChatGPT connection instructions).
#
# Usage:
#   MCP_DOMAIN=mcp.example.com MCP_API_KEY=your-secret ./zz-tools/test-oauth.sh
#

set -euo pipefail

# ---------------------------------------------------------------------------
# Colors
# ---------------------------------------------------------------------------
GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m' # No Color

pass() { echo -e "  ${GREEN}PASS${NC} $1"; }
fail() { echo -e "  ${RED}FAIL${NC} $1"; FAILURES=$((FAILURES + 1)); }
info() { echo -e "  ${CYAN}INFO${NC} $1"; }
header() { echo -e "\n${YELLOW}=== $1 ===${NC}\n"; }

FAILURES=0

# ---------------------------------------------------------------------------
# Python launcher: python3 when available, otherwise uv's managed interpreter
# ---------------------------------------------------------------------------
if command -v python3 >/dev/null 2>&1; then
    py() { python3 "$@"; }
elif command -v uv >/dev/null 2>&1; then
    py() { uv run --quiet --no-project python "$@"; }
else
    echo "ERROR: need python3 or uv (https://docs.astral.sh/uv/) to run this script." >&2
    exit 1
fi

# ---------------------------------------------------------------------------
# MCP Streamable HTTP helper: initialize session + call tools/list
#
# MCP's Streamable HTTP transport requires a session handshake:
#   1. POST initialize → get mcp-session-id header
#   2. POST tools/list with session ID + protocol version header
# Responses are SSE (event: message\ndata: {json}), not plain JSON.
# ---------------------------------------------------------------------------
MCP_PROTOCOL_VERSION="2025-03-26"

# mcp_call_tools_list <bearer_token>
# Sets MCP_TOOLS_OK=1 on success (tools list found), 0 on failure.
# Sets MCP_TOOLS_ERROR with a description on failure.
mcp_call_tools_list() {
    local TOKEN="$1"
    MCP_TOOLS_OK=0
    MCP_TOOLS_ERROR=""

    # Step A: Initialize session
    local INIT_HEADERS
    INIT_HEADERS=$(mktemp)
    local INIT_BODY
    INIT_BODY=$(curl -s -D "$INIT_HEADERS" --max-time 10 -X POST "https://${MCP_DOMAIN}/mcp" \
        -H "Authorization: Bearer ${TOKEN}" \
        -H "Content-Type: application/json" \
        -H "Accept: application/json, text/event-stream" \
        -d "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"protocolVersion\":\"${MCP_PROTOCOL_VERSION}\",\"capabilities\":{},\"clientInfo\":{\"name\":\"test-oauth\",\"version\":\"1.0\"}}}" 2>/dev/null)
    local INIT_STATUS
    INIT_STATUS=$(grep -m1 "^HTTP/" "$INIT_HEADERS" | awk '{print $2}')
    local SESSION_ID
    SESSION_ID=$(grep -i "^mcp-session-id:" "$INIT_HEADERS" | tr -d '\r' | awk '{print $2}')
    rm -f "$INIT_HEADERS"

    if [ "$INIT_STATUS" != "200" ]; then
        MCP_TOOLS_ERROR="initialize returned HTTP ${INIT_STATUS:-000}"
        return
    fi
    if [ -z "$SESSION_ID" ]; then
        MCP_TOOLS_ERROR="initialize returned 200 but no mcp-session-id header"
        return
    fi

    # Step B: Call tools/list with session
    local TOOLS_BODY
    TOOLS_BODY=$(curl -s --max-time 10 -X POST "https://${MCP_DOMAIN}/mcp" \
        -H "Authorization: Bearer ${TOKEN}" \
        -H "Content-Type: application/json" \
        -H "Accept: application/json, text/event-stream" \
        -H "mcp-session-id: ${SESSION_ID}" \
        -H "mcp-protocol-version: ${MCP_PROTOCOL_VERSION}" \
        -d '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}' 2>/dev/null)

    # Parse SSE: extract the "data:" line containing the JSON payload
    local JSON_DATA
    JSON_DATA=$(echo "$TOOLS_BODY" | grep "^data: " | head -1 | sed 's/^data: //')

    if [ -z "$JSON_DATA" ]; then
        MCP_TOOLS_ERROR="tools/list returned no SSE data (body: ${TOOLS_BODY:0:200})"
        return
    fi

    if echo "$JSON_DATA" | py -c "import sys,json; d=json.load(sys.stdin); assert 'tools' in d.get('result',{})" 2>/dev/null; then
        MCP_TOOLS_OK=1
    else
        MCP_TOOLS_ERROR="tools/list JSON missing result.tools (data: ${JSON_DATA:0:200})"
    fi
}

# ---------------------------------------------------------------------------
# Prerequisite checks
# ---------------------------------------------------------------------------
header "Prerequisites"

if [ -z "${MCP_DOMAIN:-}" ]; then
    echo -e "${RED}ERROR: MCP_DOMAIN is not set.${NC}"
    echo "Usage: MCP_DOMAIN=mcp.example.com MCP_API_KEY=secret $0"
    exit 1
fi

if [ -z "${MCP_API_KEY:-}" ]; then
    echo -e "${RED}ERROR: MCP_API_KEY is not set.${NC}"
    echo "Usage: MCP_DOMAIN=mcp.example.com MCP_API_KEY=secret $0"
    exit 1
fi

info "MCP_DOMAIN = ${MCP_DOMAIN}"
info "MCP_API_KEY = ${MCP_API_KEY:0:4}****"

# Check connectivity
HTTP_CODE=$(curl -s -o /dev/null -w "%{http_code}" "https://${MCP_DOMAIN}/.well-known/oauth-authorization-server" 2>/dev/null || echo "000")
if [ "$HTTP_CODE" = "000" ]; then
    echo -e "${RED}ERROR: Cannot reach https://${MCP_DOMAIN} -- check DNS and TLS.${NC}"
    exit 1
fi
pass "Server reachable at https://${MCP_DOMAIN}"

# ---------------------------------------------------------------------------
# TEST-03: Shared-Secret Regression
# ---------------------------------------------------------------------------
header "TEST-03: Shared-Secret Regression"

# 3a. OAuth Authorization Server metadata
RESPONSE=$(curl -s -w "\n%{http_code}" "https://${MCP_DOMAIN}/.well-known/oauth-authorization-server")
BODY=$(echo "$RESPONSE" | head -n -1)
STATUS=$(echo "$RESPONSE" | tail -n 1)

if [ "$STATUS" = "200" ] && echo "$BODY" | py -c "import sys,json; d=json.load(sys.stdin); assert 'authorization_endpoint' in d" 2>/dev/null; then
    pass "GET /.well-known/oauth-authorization-server -> 200 with authorization_endpoint"
else
    fail "GET /.well-known/oauth-authorization-server -> HTTP ${STATUS} (expected 200 with authorization_endpoint)"
fi

# 3b. OAuth Protected Resource metadata
RESPONSE=$(curl -s -w "\n%{http_code}" "https://${MCP_DOMAIN}/.well-known/oauth-protected-resource")
BODY=$(echo "$RESPONSE" | head -n -1)
STATUS=$(echo "$RESPONSE" | tail -n 1)

if [ "$STATUS" = "200" ] && echo "$BODY" | py -c "import sys,json; d=json.load(sys.stdin); assert 'resource' in d" 2>/dev/null; then
    pass "GET /.well-known/oauth-protected-resource -> 200 with resource"
else
    fail "GET /.well-known/oauth-protected-resource -> HTTP ${STATUS} (expected 200 with resource)"
fi

# 3c. Shared-secret Bearer auth on /mcp (full MCP session handshake)
mcp_call_tools_list "${MCP_API_KEY}"

if [ "$MCP_TOOLS_OK" = "1" ]; then
    pass "POST /mcp with shared-secret Bearer -> session + tools list OK"
else
    fail "POST /mcp with shared-secret Bearer -> ${MCP_TOOLS_ERROR}"
fi

# ---------------------------------------------------------------------------
# TEST-04: Full OAuth Flow
# ---------------------------------------------------------------------------
header "TEST-04: Full OAuth Flow"

# Step 1: Dynamic Client Registration
info "Step 1: Registering dynamic client..."
RESPONSE=$(curl -s -w "\n%{http_code}" -X POST "https://${MCP_DOMAIN}/register" \
    -H "Content-Type: application/json" \
    -d '{"redirect_uris":["https://httpbin.org/get"],"client_name":"Test Client","scope":"read"}')
BODY=$(echo "$RESPONSE" | head -n -1)
STATUS=$(echo "$RESPONSE" | tail -n 1)

if [ "$STATUS" = "200" ] || [ "$STATUS" = "201" ]; then
    CLIENT_ID=$(echo "$BODY" | py -c "import sys,json; print(json.load(sys.stdin)['client_id'])" 2>/dev/null || echo "")
    CLIENT_SECRET=$(echo "$BODY" | py -c "import sys,json; print(json.load(sys.stdin)['client_secret'])" 2>/dev/null || echo "")
    if [ -n "$CLIENT_ID" ] && [ -n "$CLIENT_SECRET" ]; then
        pass "POST /register -> ${STATUS} with client_id=${CLIENT_ID:0:8}..."
    else
        fail "POST /register -> ${STATUS} but missing client_id or client_secret"
        CLIENT_ID=""
    fi
else
    fail "POST /register -> HTTP ${STATUS} (expected 200 or 201)"
    CLIENT_ID=""
fi

if [ -z "$CLIENT_ID" ]; then
    info "Skipping remaining TEST-04 steps (registration failed)"
else
    # Step 2: Generate PKCE pair
    info "Step 2: Generating PKCE code_verifier and code_challenge..."
    CODE_VERIFIER=$(py -c "import secrets; print(secrets.token_urlsafe(32))")
    CODE_CHALLENGE=$(py -c "
import hashlib, base64
v = '${CODE_VERIFIER}'.encode('ascii')
d = hashlib.sha256(v).digest()
print(base64.urlsafe_b64encode(d).rstrip(b'=').decode('ascii'))
")
    pass "PKCE generated: verifier=${CODE_VERIFIER:0:8}... challenge=${CODE_CHALLENGE:0:8}..."

    # Step 3: Print authorize URL
    info "Step 3: Open this URL in your browser to authorize:"
    AUTHORIZE_URL="https://${MCP_DOMAIN}/authorize?client_id=${CLIENT_ID}&redirect_uri=https://httpbin.org/get&code_challenge=${CODE_CHALLENGE}&code_challenge_method=S256&response_type=code&scope=read&state=test123"
    echo ""
    echo -e "  ${CYAN}${AUTHORIZE_URL}${NC}"
    echo ""
    info "Log in with your OAuth credentials. After login, you will be redirected to httpbin.org."
    info "Copy the 'code' parameter from the redirect URL query string."
    echo ""

    # Step 4: Prompt for authorization code
    read -r -p "  Paste the authorization code here (or press Enter to skip): " AUTH_CODE

    if [ -z "$AUTH_CODE" ]; then
        info "Skipping token exchange (no authorization code provided)"
    else
        # Step 5: Exchange code for tokens
        info "Step 5: Exchanging authorization code for tokens..."
        RESPONSE=$(curl -s -w "\n%{http_code}" -X POST "https://${MCP_DOMAIN}/token" \
            -H "Content-Type: application/x-www-form-urlencoded" \
            -d "grant_type=authorization_code&code=${AUTH_CODE}&redirect_uri=https://httpbin.org/get&client_id=${CLIENT_ID}&client_secret=${CLIENT_SECRET}&code_verifier=${CODE_VERIFIER}")
        BODY=$(echo "$RESPONSE" | head -n -1)
        STATUS=$(echo "$RESPONSE" | tail -n 1)

        if [ "$STATUS" = "200" ]; then
            ACCESS_TOKEN=$(echo "$BODY" | py -c "import sys,json; print(json.load(sys.stdin)['access_token'])" 2>/dev/null || echo "")
            if [ -n "$ACCESS_TOKEN" ]; then
                pass "POST /token -> 200 with access_token=${ACCESS_TOKEN:0:8}..."
            else
                fail "POST /token -> 200 but missing access_token in response"
                ACCESS_TOKEN=""
            fi
        else
            fail "POST /token -> HTTP ${STATUS} (expected 200)"
            info "Response body: ${BODY}"
            ACCESS_TOKEN=""
        fi

        # Step 6: Use OAuth token to call MCP
        if [ -n "$ACCESS_TOKEN" ]; then
            info "Step 6: Calling /mcp with OAuth access token (full session handshake)..."
            mcp_call_tools_list "${ACCESS_TOKEN}"

            if [ "$MCP_TOOLS_OK" = "1" ]; then
                pass "POST /mcp with OAuth Bearer -> session + tools list OK"
            else
                fail "POST /mcp with OAuth Bearer -> ${MCP_TOOLS_ERROR}"
            fi
        else
            info "Skipping MCP call (no access token available)"
        fi
    fi
fi

# ---------------------------------------------------------------------------
# TEST-05: ChatGPT Connection Instructions
# ---------------------------------------------------------------------------
header "TEST-05: ChatGPT Connection (Manual)"

echo -e "  To connect ChatGPT to this MCP server:"
echo ""
echo -e "  1. Go to ${CYAN}ChatGPT Settings > Connected Apps${NC} (or equivalent MCP config)"
echo -e "  2. Add a new MCP server with URL: ${CYAN}https://${MCP_DOMAIN}/mcp${NC}"
echo -e "  3. ChatGPT will initiate the OAuth flow automatically:"
echo -e "     a. It calls ${CYAN}/register${NC} to register a dynamic client"
echo -e "     b. It redirects you to ${CYAN}/authorize${NC} -> ${CYAN}/login${NC}"
echo -e "     c. You log in with your OAuth credentials"
echo -e "     d. ChatGPT receives the authorization code and exchanges it for tokens"
echo -e "  4. Ask ChatGPT to search your emails (e.g., \"Search for recent invoices\")"
echo -e "  5. Verify ChatGPT can call the ${CYAN}search_emails${NC} tool and return results"
echo ""
info "This test requires a deployed HTTPS endpoint and a ChatGPT account with MCP support."

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
header "Summary"

if [ "$FAILURES" -eq 0 ]; then
    echo -e "  ${GREEN}All automated checks passed.${NC}"
else
    echo -e "  ${RED}${FAILURES} check(s) failed.${NC}"
fi

echo ""
exit "$FAILURES"
