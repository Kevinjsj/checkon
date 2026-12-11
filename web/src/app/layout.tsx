import type { Metadata } from "next";
import Link from "next/link";
import { MainNavigation } from "./main-navigation";
import "./globals.css";

export const metadata: Metadata = {
  title: "CHECKON | 약관·계약서 및 생활법률 검토",
  description: "약관·계약서 검토와 생활법률 정보를 법령·판례·생활법령 근거로 확인하는 CHECKON",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="ko">
      <head>
        <link
          rel="stylesheet"
          as="style"
          crossOrigin="anonymous"
          href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css"
        />
      </head>
      <body>
        <a href="#main-content" className="skip-link">
          본문으로 건너뛰기
        </a>
        <header className="topbar">
          <div className="topbar-inner">
            <Link href="/" className="brand">
              <span className="brand-mark" aria-hidden="true">✓</span>
              <span className="brand-word">CHECK<strong>ON</strong></span>
            </Link>
            <MainNavigation />
          </div>
        </header>
        <main id="main-content" className="container">
          {children}
        </main>
        <footer className="footer">
          <strong>CHECKON</strong>
          <span>제공하는 내용은 참고용 법률 정보입니다. 법률 자문이나 적법성 보증이 아닙니다.</span>
        </footer>
      </body>
    </html>
  );
}
