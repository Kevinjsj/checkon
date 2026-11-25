import type { Metadata } from "next";
import Link from "next/link";
import "./globals.css";

export const metadata: Metadata = {
  title: "paper_company — 한국어 약관 근거 분석",
  description: "법령·판례 근거 대조 및 검증된 인용 기반 로컬 약관 검토 도구",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="ko">
      <body>
        <a href="#main-content" className="skip-link">
          본문으로 건너뛰기
        </a>
        <header className="topbar">
          <div className="topbar-inner">
            <Link href="/" className="brand">
              paper_company 약관 분석기
            </Link>
            <nav className="nav-links" aria-label="주 메뉴">
              <Link href="/">새 분석·초안</Link>
              <Link href="/history">분석 기록</Link>
              <Link href="/cases">검증된 사례</Link>
            </nav>
          </div>
        </header>
        <main id="main-content" className="container">
          {children}
        </main>
        <footer className="footer">
          주의: 본 도구는 약관과 관련 법령·판례 근거를 구조화하여 제시하는 로컬 분석 도구이며, 법률 자문이나 적법성 보증으로 단정하지 않습니다.
        </footer>
      </body>
    </html>
  );
}
