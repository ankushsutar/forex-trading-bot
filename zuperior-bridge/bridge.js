/**
 * zuperior-bridge/bridge.js
 * -------------------------
 * Local Puppeteer automation server for Zuperior Web Terminal
 * (https://trade.zuperior.com/terminal?accountId=...).
 *
 * Uses a persistent Chrome profile (../data/zuperior_chrome_profile) so the user
 * logs in once interactively in a visible browser window. Never bypasses auth or CAPTCHA.
 */

const http = require("http");
const fs = require("fs");
const path = require("path");
const puppeteer = require("puppeteer-core");

const PORT = parseInt(process.env.ZUPERIOR_BRIDGE_PORT || "8787", 10);
const DEFAULT_URL =
  process.env.ZUPERIOR_TERMINAL_URL ||
  "https://trade.zuperior.com/terminal?accountId=20315234";
const CHROME_PATH =
  process.env.CHROME_EXECUTABLE_PATH || "/usr/bin/google-chrome-stable";
const PROFILE_DIR = path.resolve(__dirname, "../data/zuperior_chrome_profile");
const SCREENSHOT_DIR = path.resolve(__dirname, "../data/zuperior_screenshots");

fs.mkdirSync(PROFILE_DIR, { recursive: true });
fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });

let browser = null;
let page = null;

async function ensureBrowser(targetUrl = DEFAULT_URL) {
  if (browser && browser.connected && page && !page.isClosed()) {
    return page;
  }

  browser = await puppeteer.launch({
    executablePath: CHROME_PATH,
    headless: false,
    userDataDir: PROFILE_DIR,
    defaultViewport: null,
    args: [
      "--no-sandbox",
      "--disable-blink-features=AutomationControlled",
      "--start-maximized",
    ],
  });

  const pages = await browser.pages();
  page = pages.length > 0 ? pages[0] : await browser.newPage();
  await page.goto(targetUrl, { waitUntil: "domcontentloaded", timeout: 45000 });
  return page;
}

function isTerminalReady(currentUrl) {
  return (
    currentUrl &&
    currentUrl.includes("trade.zuperior.com") &&
    currentUrl.includes("/terminal") &&
    !currentUrl.includes("/login")
  );
}

async function setReactInputValue(p, el, value) {
  await el.click({ clickCount: 3 });
  await p.evaluate((input, val) => {
    const nativeSetter = Object.getOwnPropertyDescriptor(
      window.HTMLInputElement.prototype,
      "value"
    ).set;
    nativeSetter.call(input, String(val));
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
  }, el, value);
}

async function ensureMarketTab(p) {
  await p.evaluate(() => {
    const minX = window.innerWidth * 0.60;
    const nodes = Array.from(document.querySelectorAll("button, div[role='tab'], div, span"));
    for (const el of nodes) {
      const rect = el.getBoundingClientRect();
      if (rect.width < 30 || rect.height < 18 || rect.left < minX) continue;
      const txt = (el.innerText || "").trim().toLowerCase();
      if (txt === "market") {
        el.click();
        return true;
      }
    }
    return false;
  });
  await new Promise((r) => setTimeout(r, 250));
}

async function fillZuperiorOrderFields(p, volume, stop_loss, take_profit) {
  // In Zuperior's right-hand order ticket:
  // 1) Volume input sits near "Lots" in the right panel (x > 60% viewport)
  // 2) Take Profit & Stop Loss are the two inputs with placeholder="Not set" (TP first, SL second)
  let volFilled = false;
  let tpFilled = false;
  let slFilled = false;

  const rightInputs = await p.evaluateHandle(() => {
    const minX = window.innerWidth * 0.60;
    return Array.from(document.querySelectorAll("input")).filter((inp) => {
      const r = inp.getBoundingClientRect();
      return r.width > 20 && r.height > 15 && r.left >= minX;
    });
  });

  const count = await rightInputs.evaluate((arr) => arr.length);
  const notSetInputs = [];
  let volInput = null;

  for (let i = 0; i < count; i++) {
    const handle = await rightInputs.evaluateHandle((arr, idx) => arr[idx], i);
    const el = handle.asElement();
    if (!el) continue;
    const info = await el.evaluate((n) => ({
      placeholder: (n.getAttribute("placeholder") || "").toLowerCase(),
      value: (n.value || "").trim(),
      type: (n.getAttribute("type") || "").toLowerCase(),
    }));
    if (info.placeholder === "not set") {
      notSetInputs.push(el);
    } else if (!volInput && info.type !== "search") {
      volInput = el;
    }
  }

  if (volInput && volume !== undefined && volume !== null) {
    await setReactInputValue(p, volInput, volume);
    volFilled = true;
  }
  if (notSetInputs.length >= 1 && take_profit) {
    await setReactInputValue(p, notSetInputs[0], take_profit);
    tpFilled = true;
  }
  if (notSetInputs.length >= 2 && stop_loss) {
    await setReactInputValue(p, notSetInputs[1], stop_loss);
    slFilled = true;
  }

  return { volFilled, slFilled, tpFilled };
}

async function dismissIdleModal(p) {
  try {
    const dismissed = await p.evaluate(() => {
      const bodyTxt = (document.body?.innerText || "").toLowerCase();
      if (!bodyTxt.includes("are you still there") && !bodyTxt.includes("restore the session")) {
        return false;
      }
      const btns = Array.from(document.querySelectorAll("button"));
      for (const b of btns) {
        if ((b.innerText || "").trim().toLowerCase() === "refresh") {
          b.click();
          return "clicked";
        }
      }
      return "reload";
    });
    if (dismissed === "clicked") {
      await new Promise((r) => setTimeout(r, 3500));
      return true;
    }
    if (dismissed === "reload") {
      await p.reload({ waitUntil: "domcontentloaded", timeout: 20000 });
      await new Promise((r) => setTimeout(r, 3500));
      return true;
    }
  } catch (_) {}
  return false;
}

async function getZuperiorLivePrice(p, direction) {
  const word = direction === "BUY" ? "buy" : "sell";
  return await p.evaluate((w) => {
    const minX = window.innerWidth * 0.60;
    const nodes = Array.from(document.querySelectorAll("button, div[role='button'], div"));
    for (const el of nodes) {
      const rect = el.getBoundingClientRect();
      if (rect.width < 40 || rect.height < 25 || rect.left < minX) continue;
      const txt = (el.innerText || "").trim();
      const lines = txt.split("\n").map((s) => s.trim()).filter(Boolean);
      if (lines.length >= 2 && lines[0].toLowerCase() === w) {
        const numStr = lines.slice(1).join("").replace(/,/g, "");
        const parsed = parseFloat(numStr);
        if (!isNaN(parsed) && parsed > 0) return parsed;
      }
    }
    return null;
  }, word);
}

async function selectSymbol(p, symbolCandidates) {
  // Fast-path: check if the right-hand order panel already has the target symbol active
  const alreadyActive = await p.evaluate((cands) => {
    const minX = window.innerWidth * 0.65;
    const nodes = Array.from(document.querySelectorAll("span, div, h1, h2, h3, p"));
    const candsLower = cands.map((c) => c.toLowerCase());
    for (const el of nodes) {
      const r = el.getBoundingClientRect();
      if (r.left < minX || r.top > 180) continue;
      const t = (el.innerText || "").trim().toLowerCase();
      if (candsLower.includes(t)) return el.innerText.trim();
    }
    return null;
  }, symbolCandidates);
  if (alreadyActive) return alreadyActive;

  const searchSelectors = [
    'input[placeholder*="Search" i]',
    'input[type="search"]',
    'input[placeholder*="Symbol" i]',
  ];

  // Clear and search using the base symbol (e.g. BTCUSD from BTCUSDm)
  for (const cand of symbolCandidates) {
    const query = cand.replace(/m$|\.pro$/i, "");
    for (const sel of searchSelectors) {
      const inp = await p.$(sel);
      if (inp) {
        await setReactInputValue(p, inp, "");
        await inp.click({ clickCount: 3 });
        await p.keyboard.press("Backspace");
        await inp.type(query, { delay: 25 });
        await new Promise((r) => setTimeout(r, 600));
        break;
      }
    }

    // Click the matching row in the left-hand Instruments table
    const clicked = await p.evaluate((target) => {
      const targetLower = target.toLowerCase();
      const rows = Array.from(document.querySelectorAll("tr, [role='row'], div"));
      for (const r of rows) {
        const txt = (r.innerText || "").trim().toLowerCase();
        if (!txt) continue;
        // Match exact symbol cell or row starting with symbol
        if (txt === targetLower || txt.startsWith(targetLower + "\t") || txt.startsWith(targetLower + "\n")) {
          r.click();
          return target;
        }
      }
      return null;
    }, cand);

    if (clicked) {
      await new Promise((r) => setTimeout(r, 600));
      return clicked;
    }
  }
  return null;
}

async function clickZuperiorBuySell(p, direction) {
  const targetWord = direction === "BUY" ? "buy" : "sell";
  const clicked = await p.evaluate((word) => {
    // Zuperior's Sell / Buy boxes are in the right-side order panel (x > window.innerWidth * 0.65)
    const minX = window.innerWidth * 0.60;
    const candidates = Array.from(document.querySelectorAll("button, div[role='button'], div"));
    for (const el of candidates) {
      const rect = el.getBoundingClientRect();
      if (rect.width < 40 || rect.height < 25 || rect.left < minX) continue;
      const txt = (el.innerText || "").trim().toLowerCase();
      if (!txt) continue;
      const firstLine = txt.split("\n")[0].trim();
      if (firstLine === word || firstLine === `${word} by market`) {
        el.click();
        return firstLine;
      }
    }
    return null;
  }, targetWord);

  if (!clicked) return null;

  // Check if a secondary confirmation button appears (e.g. "Confirm", "Place order")
  await new Promise((r) => setTimeout(r, 600));
  await p.evaluate((word) => {
    const btns = Array.from(document.querySelectorAll("button"));
    for (const b of btns) {
      const t = (b.innerText || "").trim().toLowerCase();
      if (
        !b.disabled &&
        (t === "confirm" ||
          t.includes("confirm order") ||
          t.includes(`confirm ${word}`) ||
          t.includes("place order"))
      ) {
        b.click();
        return true;
      }
    }
    return false;
  }, targetWord);

  return clicked;
}

async function countOpenPositions(p) {
  return await p.evaluate(() => {
    const rows = document.querySelectorAll(
      '[data-testid*="position" i], [class*="position" i] tr, table tbody tr'
    );
    return rows.length;
  });
}

async function detectOrderFeedback(p) {
  return await p.evaluate(() => {
    const alerts = Array.from(
      document.querySelectorAll(
        '[role="alert"], [class*="toast" i], [class*="notification" i], [class*="snackbar" i]'
      )
    );
    return alerts
      .map((el) => (el.innerText || el.textContent || "").trim())
      .filter(Boolean)
      .slice(0, 5);
  });
}

async function placeOrder(order) {
  const {
    symbol,
    mt5_symbols = [symbol],
    direction,
    volume,
    stop_loss,
    take_profit,
    sl_distance,
    tp_distance,
    dry_run = true,
    terminal_url = DEFAULT_URL,
  } = order;

  const p = await ensureBrowser(terminal_url);
  await dismissIdleModal(p);
  const currentUrl = p.url();

  if (!isTerminalReady(currentUrl)) {
    return {
      ok: false,
      statusCode: 401,
      error:
        "Zuperior terminal is not logged in. Please complete login in the visible Chrome window.",
      current_url: currentUrl,
    };
  }

  const positionsBefore = await countOpenPositions(p);

  // 1. Select symbol & ensure Market execution tab is active
  const selectedSym = await selectSymbol(p, mt5_symbols);
  await ensureMarketTab(p);

  // Anchor SL/TP to the closing quote (Bid for BUY, Ask for SELL) so CFD spread never shrinks SL or inflates TP
  let finalSL = stop_loss;
  let finalTP = take_profit;
  const bidQuote = await getZuperiorLivePrice(p, "SELL");
  const askQuote = await getZuperiorLivePrice(p, "BUY");
  const closeRef = direction === "BUY" ? (bidQuote || askQuote) : (askQuote || bidQuote);
  if (closeRef && sl_distance && tp_distance) {
    finalSL =
      direction === "BUY"
        ? Number((closeRef - sl_distance).toFixed(2))
        : Number((closeRef + sl_distance).toFixed(2));
    finalTP =
      direction === "BUY"
        ? Number((closeRef + tp_distance).toFixed(2))
        : Number((closeRef - tp_distance).toFixed(2));
  }

  // 2. Fill Volume, Take Profit, and Stop Loss using Zuperior React inputs
  const { volFilled, slFilled, tpFilled } = await fillZuperiorOrderFields(
    p,
    volume,
    finalSL,
    finalTP
  );

  // Save pre-order screenshot for audit
  const ts = Date.now();
  const shotPath = path.join(SCREENSHOT_DIR, `order_${symbol}_${ts}.png`);
  await p.screenshot({ path: shotPath });

  if (dry_run) {
    return {
      ok: true,
      statusCode: 200,
      dry_run: true,
      selected_symbol: selectedSym,
      fields_filled: { volume: volFilled, stop_loss: slFilled, take_profit: tpFilled },
      screenshot: shotPath,
      message: `Dry-run ticket populated for ${selectedSym || symbol} ${direction} (${volume} lots).`,
    };
  }

  // 5. Click Buy / Sell Market button in Zuperior order ticket
  const clickedBtn = await clickZuperiorBuySell(p, direction);

  await new Promise((r) => setTimeout(r, 1200));
  const positionsAfter = await countOpenPositions(p);
  const feedback = await detectOrderFeedback(p);
  const afterShotPath = path.join(SCREENSHOT_DIR, `executed_${symbol}_${ts}.png`);
  await p.screenshot({ path: afterShotPath });

  if (!clickedBtn) {
    return {
      ok: false,
      statusCode: 422,
      error: `Could not locate ${direction} execution button on Zuperior order ticket.`,
      fields_filled: { symbol: !!selectedSym, volume: volFilled, stop_loss: slFilled, take_profit: tpFilled },
      screenshot: afterShotPath,
    };
  }

  return {
    ok: true,
    statusCode: 200,
    dry_run: false,
    selected_symbol: selectedSym,
    clicked_button: clickedBtn,
    fields_filled: { symbol: !!selectedSym, volume: volFilled, stop_loss: slFilled, take_profit: tpFilled },
    open_positions_before: positionsBefore,
    open_positions_after: positionsAfter,
    verified_position_opened: positionsAfter > positionsBefore,
    fill_price: closeRef || null,
    bid: bidQuote || null,
    ask: askQuote || null,
    terminal_feedback: feedback,
    screenshot: afterShotPath,
    message: `Order submitted on Zuperior: ${selectedSym || symbol} ${direction} ${volume} lots (Positions: ${positionsBefore} -> ${positionsAfter}).`,
  };
}

function readJsonBody(req) {
  return new Promise((resolve, reject) => {
    let raw = "";
    req.on("data", (chunk) => (raw += chunk));
    req.on("end", () => {
      try {
        resolve(raw ? JSON.parse(raw) : {});
      } catch (e) {
        reject(e);
      }
    });
  });
}

const server = http.createServer(async (req, res) => {
  res.setHeader("Content-Type", "application/json");
  try {
    if (req.method === "GET" && req.url === "/health") {
      const connected = !!(browser && browser.connected && page && !page.isClosed());
      const currentUrl = connected ? page.url() : null;
      res.writeHead(200);
      res.end(
        JSON.stringify({
          ok: true,
          browser_open: connected,
          logged_in: isTerminalReady(currentUrl),
          current_url: currentUrl,
        })
      );
      return;
    }

    if (req.method === "POST" && req.url === "/open") {
      const body = await readJsonBody(req);
      const p = await ensureBrowser(body.terminal_url || DEFAULT_URL);
      res.writeHead(200);
      res.end(
        JSON.stringify({
          ok: true,
          browser_open: true,
          logged_in: isTerminalReady(p.url()),
          current_url: p.url(),
        })
      );
      return;
    }

    if (req.method === "POST" && req.url === "/order") {
      const body = await readJsonBody(req);
      const result = await placeOrder(body);
      res.writeHead(result.statusCode || 200);
      res.end(JSON.stringify(result));
      return;
    }

    if (req.method === "POST" && req.url === "/quote") {
      const body = await readJsonBody(req);
      const p = await ensureBrowser(body.terminal_url || DEFAULT_URL);
      await dismissIdleModal(p);
      if (!isTerminalReady(p.url())) {
        res.writeHead(401);
        res.end(JSON.stringify({ ok: false, error: "Not logged in to Zuperior" }));
        return;
      }
      const mt5Symbols = body.mt5_symbols || [body.symbol];
      const selectedSym = await selectSymbol(p, mt5Symbols);
      const bid = await getZuperiorLivePrice(p, "SELL");
      const ask = await getZuperiorLivePrice(p, "BUY");
      const mid = bid && ask ? Number(((bid + ask) / 2).toFixed(2)) : bid || ask || null;
      const spread = bid && ask ? Number((ask - bid).toFixed(2)) : null;
      res.writeHead(200);
      res.end(JSON.stringify({ ok: !!(bid || ask), selected_symbol: selectedSym, bid, ask, mid, spread }));
      return;
    }

    if (req.method === "GET" && req.url === "/positions") {
      const p = await ensureBrowser();
      const positions = await p.evaluate(() => {
        const rows = Array.from(document.querySelectorAll('[data-testid*="position" i], [class*="position" i] tr, table tbody tr'));
        return rows.map((r) => (r.innerText || "").trim()).filter(Boolean);
      });
      res.writeHead(200);
      res.end(JSON.stringify({ ok: true, count: positions.length, positions }));
      return;
    }

    if (req.method === "POST" && req.url === "/screenshot") {
      const p = await ensureBrowser();
      const shotPath = path.join(SCREENSHOT_DIR, "latest.png");
      await p.screenshot({ path: shotPath });
      res.writeHead(200);
      res.end(JSON.stringify({ ok: true, screenshot: shotPath, url: p.url() }));
      return;
    }

    res.writeHead(404);
    res.end(JSON.stringify({ ok: false, error: "Not found" }));
  } catch (err) {
    res.writeHead(500);
    res.end(JSON.stringify({ ok: false, error: err.message }));
  }
});

const HOST = process.env.ZUPERIOR_BRIDGE_HOST || "0.0.0.0";
server.listen(PORT, HOST, () => {
  console.log(`Zuperior Puppeteer Bridge listening on http://${HOST}:${PORT}`);
});

// Prevent Zuperior's 2-hour idle timeout modal by nudging mouse & dismissing modal every 15 minutes
setInterval(async () => {
  try {
    if (browser && browser.connected && page && !page.isClosed()) {
      await dismissIdleModal(page);
      await page.mouse.move(400 + Math.floor(Math.random() * 20), 300 + Math.floor(Math.random() * 20));
    }
  } catch (_) {}
}, 15 * 60 * 1000);
