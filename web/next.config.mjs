export default {
  poweredByHeader: false,
  async rewrites() {
    return [{ source: "/session/:path*", destination: (process.env.CONTROL_URL || "http://localhost:8000") + "/session/:path*" }];
  },
};
