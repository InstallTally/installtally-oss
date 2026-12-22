declare global {
  namespace App {
    interface Locals {
      config: import('./lib/server/security.js').AppConfig;
      session: string | null;
      csrf: string | null;
      oauthCallbackOrigin?: string;
      providerLogin?: string | null;
      me: { account: { id: string; created_at: number }; contact: { email: string | null; news: boolean | null; news_wording: string }; workspaces: { id: string; name: string; role: string }[]; capabilities?: { google_play_connections?: boolean; app_store_connections?: boolean; meta_ads_connections?: boolean; google_analytics_connections?: boolean; revenuecat_connections?: boolean; google_play_sales?: boolean; background_provider_setup?: boolean } } | null;
    }
  }
}
export {};
