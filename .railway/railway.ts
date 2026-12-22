import { defineRailway, project, service } from "railway/iac";

export default defineRailway(() => {
  const app = service("ai-staging", {
    build: "pip install --disable-pip-version-check -r requirements.txt",
    start: "python -c 'import bot, inspect, time; assert len(bot.AI_COPY_SLOTS) == 4; assert inspect.iscoroutinefunction(bot.generate_ai_copy); print(\"AI staging import OK; slots=4\", flush=True); time.sleep(86400)'",
    env: {
      PYTHONUNBUFFERED: "1",
    },
  });

  return project("biometrik-dse-ai-staging", { resources: [app] });
});
