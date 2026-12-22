import { defineRailway, project, service, volume } from "railway/iac";

export default defineRailway(() => {
  const data = volume("ai-staging-data", {
    region: "iad",
    sizeMB: 500,
  });

  const app = service("ai-staging", {
    build: "pip install --disable-pip-version-check -r requirements.txt",
    start: "python staging_healthcheck.py",
    healthcheck: "/health",
    volumeMounts: {
      "/data": data,
    },
    env: {
      PYTHONUNBUFFERED: "1",
    },
  });

  return project("biometrik-dse-ai-staging", { resources: [app, data] });
});
