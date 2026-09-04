(function (global) {
  "use strict";

  const NB = global.NB = global.NB || {};

  // APScheduler uses 0=Monday and 6=Sunday for numeric weekdays. Cronstrue
  // uses the Linux convention 0=Sunday and 6=Saturday.
  function normalizeApschedulerCronForCronstrue(expr) {
    if (!expr || typeof expr !== "string") return expr;
    const parts = expr.trim().split(/\s+/);
    if (parts.length !== 5) return expr;

    const apsToLinuxDow = (value) => (value === 6 ? 0 : value + 1);

    const mapDowSegment = (segment) => {
      const value = (segment || "").trim();
      if (!value || value === "*" || /[A-Za-z]/.test(value)) return value;

      const match = value.match(/^(?:(\d+)(?:-(\d+))?|\*)(?:\/(\d+))?$/);
      if (!match) return value;

      const start = match[1] === undefined ? 0 : Number(match[1]);
      const end = match[2] === undefined ? (match[3] === undefined ? start : 6) : Number(match[2]);
      const step = match[3] === undefined ? 1 : Number(match[3]);
      if (
        !Number.isInteger(start) || !Number.isInteger(end) || !Number.isInteger(step)
        || start < 0 || start > 6 || end < 0 || end > 6 || step <= 0 || start > end
      ) {
        return value;
      }

      const linuxDays = [];
      for (let day = start; day <= end; day += step) {
        linuxDays.push(apsToLinuxDow(day));
      }
      const uniqueDays = Array.from(new Set(linuxDays)).sort((a, b) => a - b);
      return uniqueDays.length === 7 ? "*" : uniqueDays.join(",");
    };

    parts[4] = parts[4]
      .split(",")
      .map(mapDowSegment)
      .join(",");
    return parts.join(" ");
  }

  NB.cron = Object.assign(NB.cron || {}, {
    normalizeApschedulerCronForCronstrue,
  });
})(window);
