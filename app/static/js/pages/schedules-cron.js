window.NB.ready(function initSchedulesCron() {
      const controller = new AbortController();
      const localeCapabilities = (window.NB && window.NB.i18n && window.NB.i18n.capabilities) || {};
      function updateCronMeaning(inputEl, targetEl) {
        if (!inputEl || !targetEl) return;
        const val = inputEl.value || inputEl.getAttribute("data-cron");
        if (!val) {
          targetEl.textContent = "";
          return;
        }
        try {
          const normalizedCron = NB.cron.normalizeApschedulerCronForCronstrue(val);
          let meaning = cronstrue.toString(normalizedCron, {
            locale: localeCapabilities.cron_locale || "en",
            use24HourTimeFormat: true 
          });
          
          if (localeCapabilities.uses_han && meaning.startsWith(NB.t("js.schedule_stats_cron.at"))) {
            const timeMatch = meaning.match(/^在\s?(\d{2}:\d{2})/);
            if (timeMatch) {
              const timeStr = timeMatch[1];
              let rest = meaning.replace(timeMatch[0], "").replace(/^[,\s，]+/, "");
              
              if (!rest) {
                meaning = NB.t("js.schedule_stats_cron.daily") + timeStr;
              } else if (rest.startsWith(NB.t("js.schedule_stats_cron.only_on"))) {
                meaning = rest.replace(NB.t("js.schedule_stats_cron.only_on"), NB.t("js.schedule_stats_cron.weekly")) + " " + timeStr;
              } else if (rest.includes(NB.t("js.schedule_stats_cron.day"))) {
                meaning = rest.replace(/在每月的第\s?(\d+)\s?天/, NB.t("js.schedule_stats_cron.day_1_of_every_month")) + " " + timeStr;
              } else {
                // 其他复杂情况，至少把时间挪到后面，去掉开头的“在”
                meaning = rest + " " + timeStr;
              }
            }
          }

          targetEl.textContent = meaning;
          targetEl.classList.remove("text-danger");
          targetEl.classList.add("text-primary");
        } catch (e) {
          targetEl.textContent = NB.t("js.schedule_stats_cron.invalid_cron_expression");
          targetEl.classList.remove("text-primary");
          targetEl.classList.add("text-danger");
        }
      }

      // 列表中的表达式识别
      document.querySelectorAll(".js-cron-meaning").forEach(el => updateCronMeaning(el, el));

      // 如果是管理员，添加输入框实时识别
      const cronInput = document.getElementById("crontab-input");
      const cronMeaning = document.getElementById("crontab-meaning");
      if (cronInput && cronMeaning) {
        cronInput.addEventListener("input", () => updateCronMeaning(cronInput, cronMeaning), { signal: controller.signal });
        updateCronMeaning(cronInput, cronMeaning);
      }
      document.querySelectorAll("[data-cron-example]").forEach((example) => {
        const applyExample = () => {
          if (!cronInput) return;
          cronInput.value = example.dataset.cronExample || "";
          cronInput.dispatchEvent(new Event("input", { bubbles: true }));
        };
        example.addEventListener("click", applyExample, { signal: controller.signal });
        example.addEventListener("keydown", (event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            applyExample();
          }
        }, { signal: controller.signal });
      });

      // 弹窗自动唤起与 URL 清理
      const scheduleModalEl = document.getElementById('scheduleModal');
      let scheduleModal = null;
      if (scheduleModalEl) {
        scheduleModal = bootstrap.Modal.getOrCreateInstance(scheduleModalEl);
        
        // 如果 URL 中有 edit 参数，自动打开弹窗
        const urlParams = new URLSearchParams(window.location.search);
        if (urlParams.has('edit')) {
          scheduleModal.show();
        }

        // 弹窗关闭后，如果 URL 中有 edit 参数，则清理并刷新（或直接修改 URL）
        scheduleModalEl.addEventListener('hidden.bs.modal', function () {
          if (urlParams.has('edit')) {
            window.location.href = '/schedules';
          }
        }, { signal: controller.signal });

        // 如果没有打开弹窗（即不是通过 edit 参数进来的），则显示返回列表按钮（如果存在）
        if (!urlParams.has('edit')) {
          const backBtn = document.getElementById('back-to-list-btn');
          if (backBtn) backBtn.classList.remove('d-none');
        }
      }
      return () => {
        controller.abort();
        scheduleModal?.dispose();
      };
    }, { name: "schedules-cron" });
