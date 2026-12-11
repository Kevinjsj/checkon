/**
 * CHECKON 단일 진입점 로컬 리버스 프록시 (Port 8080)
 * - /api/* , /openapi.json , /docs -> FastAPI (127.0.0.1:8000) 무제한 스트리밍(SSE 포함)
 * - 그 외 모든 경로 -> Next.js (127.0.0.1:3000) (WebSocket 업그레이드 포함)
 *
 * Cloudflare Quick Tunnel이 이 포트(8080) 하나만 연결하면 프론트엔드와 백엔드가
 * 동일 오리진(https://*.trycloudflare.com)으로 동작합니다.
 */
import http from "node:http";
import net from "node:net";

const LISTEN_HOST = process.env.PROXY_HOST || "127.0.0.1";
const LISTEN_PORT = Number(process.env.PROXY_PORT || 8080);
const API_HOST = "127.0.0.1";
const API_PORT = 8000;
const WEB_HOST = "127.0.0.1";
const WEB_PORT = 3000;

function pickUpstream(url = "/") {
  if (
    url === "/api" ||
    url.startsWith("/api/") ||
    url === "/openapi.json" ||
    url.startsWith("/docs") ||
    url.startsWith("/redoc")
  ) {
    return { host: API_HOST, port: API_PORT, isApi: true };
  }
  return { host: WEB_HOST, port: WEB_PORT, isApi: false };
}

const server = http.createServer((req, res) => {
  const target = pickUpstream(req.url);
  const headers = { ...req.headers };
  if (req.headers.host) {
    headers["x-forwarded-host"] = req.headers.host;
  }
  headers["x-forwarded-proto"] = headers["x-forwarded-proto"] || "http";
  headers.host = `${target.host}:${target.port}`;

  const upstream = http.request(
    {
      hostname: target.host,
      port: target.port,
      path: req.url,
      method: req.method,
      headers,
    },
    (upRes) => {
      res.writeHead(upRes.statusCode || 502, upRes.headers);
      // SSE 스트리밍 버퍼링 없이 즉시 전달
      upRes.pipe(res);
    },
  );

  // LLM 장시간 분석/스트리밍 중 소켓 타임아웃 방지
  upstream.setTimeout(0);
  req.setTimeout(0);
  res.setTimeout(0);

  upstream.on("error", (err) => {
    if (!res.headersSent) {
      res.writeHead(502, { "Content-Type": "application/json; charset=utf-8" });
      res.end(
        JSON.stringify({
          code: "upstream_unavailable",
          detail: `로컬 ${target.isApi ? "백엔드(8000)" : "프론트엔드(3000)"} 연결 실패: ${err.message}`,
        }),
      );
    } else {
      res.end();
    }
  });

  req.pipe(upstream);
});

server.on("upgrade", (req, socket, head) => {
  const target = pickUpstream(req.url);
  const upstreamSocket = net.connect(target.port, target.host, () => {
    const reqLine = `${req.method} ${req.url} HTTP/${req.httpVersion}\r\n`;
    const rawHeaders = Object.entries(req.headers)
      .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : v}`)
      .join("\r\n");
    upstreamSocket.write(reqLine + rawHeaders + "\r\n\r\n");
    if (head && head.length) upstreamSocket.write(head);
    upstreamSocket.pipe(socket);
    socket.pipe(upstreamSocket);
  });
  upstreamSocket.on("error", () => socket.destroy());
  socket.on("error", () => upstreamSocket.destroy());
});

server.listen(LISTEN_PORT, LISTEN_HOST, () => {
  console.log(`CHECKON public proxy listening on http://${LISTEN_HOST}:${LISTEN_PORT}`);
});
