import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "KAMI-CRAFT | ペーパークラフト作成ツール",
  description:
    "3Dモデルをアップロードするだけで、のりしろ付きのカラー展開図(PDF)を自動作成。 Upload a 3D model and get a full-color papercraft template.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="ja">
      <body>{children}</body>
    </html>
  );
}
