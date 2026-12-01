import { GeistSans } from 'geist/font/sans';
import { GeistMono } from 'geist/font/mono';
import "./globals.css";

import { WorkflowProvider } from "../contexts/WorkflowContext";
import { ThemeProvider } from "./components/ThemeProvider";
import { CapabilitiesProvider } from '../contexts/CapabilitiesContext';
import { readCapabilities } from '../services/capabilities';

export const metadata = { 
  title: "HAVEN Trade AI | 跨境商品利润决策",
  description: "匹配美国及欧盟关税规则，测算贡献利润并比较定价情景。",
};

export const viewport = {
  themeColor: '#f8fafc',
};

export default async function RootLayout({ children }) {
  const initial = await readCapabilities();
  return (
    <html lang="zh-CN" suppressHydrationWarning>
      <body className={`${GeistSans.variable} ${GeistMono.variable} font-sans antialiased`}>
        <a href="#main-content" className="skip-link">跳到主要内容</a>
        <ThemeProvider
          attribute="class"
          defaultTheme="light"
          enableSystem
          disableTransitionOnChange
        >
          <CapabilitiesProvider initial={initial}>
            <WorkflowProvider>{children}</WorkflowProvider>
          </CapabilitiesProvider>
        </ThemeProvider>
      </body>
    </html>
  );
}
