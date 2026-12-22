import { defineRailway, project, service, volume } from "railway/iac";

export default defineRailway(() => {
  const data = volume("ai-staging-data", {
    region: "iad",
    sizeMB: 500,
  });

  const app = service("ai-staging", {
    build: "pip install --disable-pip-version-check -r requirements.txt",
    start: "python -c 'import os, pathlib, sqlite3, time, inspect; p=pathlib.Path(os.getenv(\"RAILWAY_VOLUME_MOUNT_PATH\") or \"/data\"); assert p.is_dir(), \"staging volume is not mounted\"; db=p/\"biometrik_dse.sqlite3\"; sqlite3.connect(db).close() if not db.exists() else None; import bot; assert len(bot.AI_COPY_SLOTS) == 4; assert inspect.iscoroutinefunction(bot.generate_ai_copy); print(\"AI staging import OK; slots=4; isolated database file present\", flush=True); time.sleep(86400)'",
    volumeMounts: {
      "/data": data,
    },
    env: {
      PYTHONUNBUFFERED: "1",
    },
  });

  return project("biometrik-dse-ai-staging", { resources: [app, data] });
});
