(() => {
  const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"];
  const state = {
    data: null,
    selectedView: getViewFromUrl(),
    todayWeekday: getTodayWeekday(),
    dishIndex: new Map(),
  };

  function getHelsinkiNow() {
    try {
      const parts = new Intl.DateTimeFormat("en-GB", {
        timeZone: "Europe/Helsinki",
        weekday: "long",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      }).formatToParts(new Date());
      const map = Object.fromEntries(parts.map((p) => [p.type, p.value]));
      const h = parseInt(map.hour, 10) % 24;
      const m = parseInt(map.minute, 10);
      const weekday = WEEKDAYS.includes(map.weekday) ? map.weekday : null;
      return { weekday, minutes: h * 60 + m };
    } catch (_) {
      const d = new Date();
      const idx = d.getDay();
      return {
        weekday: idx >= 1 && idx <= 5 ? WEEKDAYS[idx - 1] : null,
        minutes: d.getHours() * 60 + d.getMinutes(),
      };
    }
  }

  function getTodayWeekday() {
    return getHelsinkiNow().weekday;
  }

  function parseMinutes(hhmm) {
    const [h, m] = hhmm.split(":").map((x) => parseInt(x, 10));
    return h * 60 + m;
  }

  function buildLunchStatusBadge(rest) {
    if (!state.todayWeekday || state.selectedView !== state.todayWeekday) {
      return "";
    }
    const { minutes } = getHelsinkiNow();
    let openMin = null;
    let closeMin = null;
    let openLabel = "";

    if (rest.id === "tietotekniikantalo") {
      openMin = 10 * 60 + 30;
      closeMin = 18 * 60;
      openLabel = "10:30";
    } else {
      const m = String(rest.hours || "").match(/(\d{1,2}:\d{2})\s*[–-]\s*(\d{1,2}:\d{2})/);
      if (m) {
        openLabel = m[1];
        openMin = parseMinutes(m[1]);
        closeMin = parseMinutes(m[2]);
      }
    }

    if (openMin === null || closeMin === null) return "";

    if (minutes < openMin) {
      return `<span class="hours-status-pill closed">Opens ${esc(openLabel)}</span>`;
    }
    if (minutes >= closeMin) {
      return `<span class="hours-status-pill closed">Lunch ended</span>`;
    }

    const rem = closeMin - minutes;
    const lateMatch = String(rest.hours || "").match(/Late lunch\s+(\d{1,2}:\d{2})\s*[–-]\s*(\d{1,2}:\d{2})/i);
    if (lateMatch) {
      const lateStart = parseMinutes(lateMatch[1]);
      const lateEnd = parseMinutes(lateMatch[2]);
      if (minutes >= lateStart && minutes < lateEnd) {
        return `<span class="hours-status-pill closing">Late lunch €7.90 (${lateEnd - minutes}m left)</span>`;
      }
    }

    if (rem <= 30) {
      return `<span class="hours-status-pill closing">Closing in ${rem}m</span>`;
    }
    return `<span class="hours-status-pill open">Open now</span>`;
  }

  function getDefaultWeekday() {
    return getTodayWeekday() || "Monday";
  }

  function parseViewToken(raw) {
    const tok = String(raw || "").trim().toLowerCase();
    if (!tok) return null;
    if (tok === "week" || tok === "weekly" || tok === "overview") return "WEEKLY";
    const dayMatch = WEEKDAYS.find((d) => d.toLowerCase() === tok);
    return dayMatch || null;
  }

  function getViewFromUrl() {
    const hashTok = window.location.hash.replace(/^#\/?/, "");
    const fromHash = parseViewToken(hashTok);
    if (fromHash) return fromHash;

    const params = new URLSearchParams(window.location.search);
    const fromQuery = parseViewToken(params.get("view") || params.get("day"));
    if (fromQuery) return fromQuery;

    return getDefaultWeekday();
  }

  function syncUrl(view) {
    const targetHash = view === "WEEKLY" ? "#week" : `#${view.toLowerCase()}`;
    if (window.location.hash !== targetHash && window.history?.replaceState) {
      window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}${targetHash}`);
    }
  }

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function isPorkTrigger(dish) {
    return dish.pork_status === "confirmed" || dish.pork_status === "likely";
  }

  function isBeefDish(dish) {
    return dish.protein_type === "Beef" || dish.protein_type === "Chicken & Beef";
  }

  function isChickenDish(dish) {
    return dish.protein_type === "Chicken" || dish.protein_type === "Chicken & Beef";
  }

  function isVegOrVegan(dish) {
    return dish.protein_type === "Vegan" || dish.protein_type === "Vegetarian";
  }

  function mainPriorityRank(dish) {
    let base = 6;
    if (dish.protein_type === "Chicken & Beef") base = 0;
    else if (dish.protein_type === "Beef") base = 1;
    else if (dish.protein_type === "Chicken") base = 2;
    else if (dish.protein_type === "Fish / Seafood") base = 3;
    else if (dish.protein_type === "Meat (Unspecified)" || dish.protein_type === "Mixed / Other") base = 4;
    else if (isPorkTrigger(dish)) base = 5;
    return dish.excellent_meat_choice ? base - 0.5 : base;
  }

  function restaurantBcScore(rest, day) {
    const mains = (rest.days?.[day]?.dishes || []).filter((d) => d.is_main_course);
    const beef = mains.filter(isBeefDish).length;
    const chicken = mains.filter(isChickenDish).length;
    const excellent = mains.filter((d) => d.excellent_meat_choice).length;
    return (beef > 0 && chicken > 0 ? 100 : 0) + (beef > 0 || chicken > 0 ? 50 : 0) + beef * 10 + chicken * 8 + excellent * 15;
  }

  function restaurantHasPork(dayData) {
    return Boolean(dayData?.summary?.has_pork_in_mains);
  }

  function buildPorkBadge(dish) {
    if (dish.pork_status === "confirmed") {
      return `<span class="pill pill-pork">PORK</span>`;
    }
    if (dish.pork_status === "likely") {
      return `<span class="pill pill-likely-pork">LIKELY PORK</span>`;
    }
    if (dish.pork_status === "verify_meat") {
      return `<span class="pill pill-verify">Verify Meat</span>`;
    }
    return "";
  }

  function renderDishCard(dish, rest) {
    state.dishIndex.set(dish.id, { dish, rest });
    const hasBeef = isBeefDish(dish);
    const hasChicken = isChickenDish(dish);
    const highlightClass = isPorkTrigger(dish)
      ? "is-pork"
      : dish.unclear_beef
      ? "is-unclear-beef"
      : hasBeef && hasChicken
      ? "is-beef-chicken"
      : hasBeef
      ? "is-beef"
      : hasChicken
      ? "is-chicken"
      : "";
    const isVeg = dish.protein_type === "Vegan" || dish.protein_type === "Vegetarian";

    const imgHtml = dish.image_url
      ? `<img src="${esc(dish.image_url)}" alt="${esc(dish.title_en)}" loading="lazy" referrerpolicy="no-referrer"
           onerror="this.parentElement.innerHTML='<div class=&quot;img-fallback&quot;><span>🍽️</span><span>No photo preview</span></div>'" />`
      : `<div class="img-fallback"><span>🍽️</span><span>${esc(dish.category)}</span></div>`;

    const portionHtml = dish.portion_limit
      ? `<span class="pill pill-portion">🥩 ${esc(dish.portion_limit)}</span>`
      : "";

    let proteinHtml = "";
    if (!isPorkTrigger(dish)) {
      if (hasBeef && hasChicken) {
        proteinHtml = `<span class="pill pill-beef">🥩 BEEF</span><span class="pill pill-chicken">🍗 CHICKEN</span>`;
      } else if (hasBeef) {
        proteinHtml = `<span class="pill pill-beef">🥩 BEEF</span>`;
      } else if (hasChicken) {
        proteinHtml = `<span class="pill pill-chicken">🍗 CHICKEN</span>`;
      } else if (dish.unclear_beef) {
        proteinHtml = `<span class="pill pill-unclear-q">? Beef unclear</span>`;
      } else {
        proteinHtml = `<span class="pill pill-protein ${isVeg ? "veg" : ""}">${esc(dish.protein_type)}</span>`;
      }
    }

    const photoProteinBadge = dish.unclear_beef && !isPorkTrigger(dish)
      ? `<span class="photo-question-tag" title="Meat animal not clearly specified (unknown if beef)">?</span>`
      : !isPorkTrigger(dish) && (hasBeef || hasChicken)
        ? hasBeef && hasChicken
          ? `<span class="photo-protein-tag beef-chicken">🥩🍗 BEEF &amp; CHICKEN</span>`
          : hasBeef
          ? `<span class="photo-protein-tag beef">🥩 BEEF</span>`
          : `<span class="photo-protein-tag chicken">🍗 CHICKEN</span>`
        : "";

    const dietHtml = (dish.diet_codes || [])
      .slice(0, 4)
      .map((c) => `<span class="pill pill-diet">${esc(c)}</span>`)
      .join("");

    const reasonHtml =
      isPorkTrigger(dish) && dish.pork_reasons && dish.pork_reasons.length
        ? `<div class="pork-reason-note">⚠ ${esc(dish.pork_reasons[0])}</div>`
        : "";

    const srcBadge = dish.image_url && dish.image_source && dish.image_source !== "none"
      ? `<span class="img-source-tag">${esc(dish.image_source)}</span>`
      : "";

    const excellentClass = dish.excellent_meat_choice ? "is-excellent" : "";
    const excellentStampHtml = dish.excellent_meat_choice
      ? `<div class="excellent-stamp-wrap"><span class="excellent-stamp">✓ EXCELLENT CHOICE</span></div>`
      : "";

    return `
      <article class="dish-card ${highlightClass} ${excellentClass}" data-dish-id="${esc(dish.id)}">
        <div class="dish-img-wrap">
          ${imgHtml}
          <span class="category-chip">${esc(dish.category)}</span>
          ${photoProteinBadge}
          ${srcBadge}
        </div>
        <div class="dish-body">
          ${excellentStampHtml}
          <div class="dish-title-en">${esc(dish.title_en)}</div>
          ${dish.title_fi ? `<div class="dish-title-fi">${esc(dish.title_fi)}</div>` : ""}
          <div class="badge-row">
            ${buildPorkBadge(dish)}
            ${portionHtml}
            ${proteinHtml}
            ${dietHtml}
          </div>
          ${reasonHtml}
          <div class="dish-footer">
            <span class="dish-price">${esc(dish.price || rest.student_price || "")}</span>
            <a class="gimg-link" href="${esc(dish.google_images_url)}" target="_blank" rel="noopener noreferrer"
               onclick="event.stopPropagation()">Google Images ↗</a>
          </div>
        </div>
      </article>
    `;
  }

  function renderSideCard(dish, rest) {
    state.dishIndex.set(dish.id, { dish, rest });
    const porkClass = isPorkTrigger(dish) ? "is-pork" : "";
    const isVegMain = Boolean(dish.is_main_course) && isVegOrVegan(dish);
    const vegSideClass = isVegMain ? "is-veg-side" : "";
    const thumbHtml = dish.image_url
      ? `<img class="side-thumb" src="${esc(dish.image_url)}" alt="${esc(dish.title_en)}" loading="lazy" referrerpolicy="no-referrer"
           onerror="this.style.display='none'" />`
      : "";

    const portionHtml = dish.portion_limit
      ? `<span class="pill pill-portion">${esc(dish.portion_limit)}</span>`
      : "";

    const vegPillHtml = isVegMain
      ? `<span class="side-veg-pill">🌿 ${esc(dish.protein_type)}</span>`
      : "";

    const dietTags = (dish.diet_codes || []).slice(0, 3).join(", ");

    return `
      <div class="side-card ${porkClass} ${vegSideClass}" data-dish-id="${esc(dish.id)}">
        ${thumbHtml}
        <div class="side-info">
          <div class="side-cat">${esc(dish.category)}</div>
          <div class="side-title">${esc(dish.title_en)}</div>
          <div class="side-meta">
            ${vegPillHtml}
            ${buildPorkBadge(dish)}
            ${portionHtml}
            ${dietTags ? `<span>[${esc(dietTags)}]</span>` : ""}
            ${dish.price ? `<span>${esc(dish.price)}</span>` : ""}
            <a class="gimg-link" href="${esc(dish.google_images_url)}" target="_blank" rel="noopener noreferrer"
               onclick="event.stopPropagation()">Photos ↗</a>
          </div>
        </div>
      </div>
    `;
  }

  function renderRestaurantRow(rest, dayData, isPorkTable) {
    const allDishes = dayData?.dishes || [];
    const mains = allDishes
      .filter((d) => d.is_main_course && !isVegOrVegan(d))
      .slice()
      .sort((a, b) => mainPriorityRank(a) - mainPriorityRank(b));
    const sides = allDishes
      .filter((d) => !d.is_main_course || isVegOrVegan(d))
      .slice()
      .sort((a, b) => {
        const aVeg = a.is_main_course && isVegOrVegan(a) ? 0 : 1;
        const bVeg = b.is_main_course && isVegOrVegan(b) ? 0 : 1;
        return aVeg - bVeg;
      });
    const summary = dayData?.summary || {};

    const beefCount = mains.filter(isBeefDish).length;
    const chickenCount = mains.filter(isChickenDish).length;
    const bcPills = [];
    if (beefCount > 0) bcPills.push(`<span class="pill pill-beef">🥩 ${beefCount} Beef</span>`);
    if (chickenCount > 0) bcPills.push(`<span class="pill pill-chicken">🍗 ${chickenCount} Chicken</span>`);
    const bcPillsHtml = bcPills.length ? `<div class="rest-bc-pills">${bcPills.join("")}</div>` : "";

    const excellentDishes = mains.filter((d) => d.excellent_meat_choice);
    const excellentBoxHtml = excellentDishes.length
      ? `<div class="rest-excellent-box">
           <span class="excellent-stamp sm">✓ EXCELLENT CHOICE</span>
           <div class="rest-excellent-sub">${excellentDishes.map((d) => esc(d.title_en)).join(" · ")}</div>
         </div>`
      : "";

    const unclearDishes = mains.filter((d) => d.unclear_beef);
    const unclearBoxHtml = unclearDishes.length
      ? `<div class="rest-unclear-box"><span class="rest-unclear-q">?</span><span>Meat type unclear (not stated if beef)</span></div>`
      : "";

    const priceClass = rest.price_tier === "budget" ? "budget" : "over10";
    const meatSummary = `${summary.meat_fish_main_count || 0} meat/fish + ${summary.veg_main_count || 0} veg main courses`;

    let porkAlertHtml = "";
    const porkMains = summary.pork_dishes_mains || [];
    const porkOther = summary.pork_dishes_other || [];
    if (isPorkTable && porkMains.length) {
      const items = porkMains.map((p) => `• ${esc(p.title_en)}`).join("<br>");
      porkAlertHtml = `
        <div class="pork-alert-box">
          <strong>Pork Detected:</strong>
          ${items}
        </div>
      `;
    } else if (!isPorkTable && porkOther.length) {
      const items = porkOther.map((p) => esc(p.title_en)).join(", ");
      porkAlertHtml = `
        <div class="pork-alert-box">
          <strong>Note in Soups/Salads:</strong>
          Pork in side item: ${items}
        </div>
      `;
    }

    const portionNoteHtml = rest.is_portion_limited
      ? `<div class="meat-count-box">🎓 <strong>€3.10 per course</strong><br>${esc(meatSummary)} (veg moved right) — see piece/fillet limits on each card</div>`
      : `<div class="meat-count-box">🍽️ ${esc(meatSummary)}</div>`;

    const themeHtml = dayData?.theme ? `<div class="theme-pill">${esc(dayData.theme)}</div>` : "";

    const mainsHtml = mains.length
      ? `<div class="dish-grid">${mains.map((d) => renderDishCard(d, rest)).join("")}</div>`
      : `<div class="empty-row-cell">Vegetarian-only mains today (listed on the right →).</div>`;

    const sidesHtml = sides.length
      ? `<div class="sides-list">${sides.map((d) => renderSideCard(d, rest)).join("")}</div>`
      : `<div class="empty-row-cell">No veg options, soups, or desserts listed.</div>`;

    const priceLabel = rest.price_tier === "budget"
      ? `🎓 Student ${rest.student_price}`
      : `🥗 Buffet ${rest.student_price}`;
    const statusPill = buildLunchStatusBadge(rest);

    return `
      <tr id="rest-${esc(rest.id)}">
        <td class="col-restaurant">
          <a class="rest-name" href="${esc(rest.url)}" target="_blank" rel="noopener noreferrer">
            ${esc(rest.name)} ↗
          </a>
          <div class="rest-meta">${esc(rest.address)}</div>
          <div class="rest-meta">🕒 ${esc(rest.hours)} ${statusPill}</div>
          <span class="price-badge ${priceClass}">${esc(priceLabel)}</span>
          <div class="price-detail">${esc(rest.price_summary)}</div>
          ${excellentBoxHtml}
          ${unclearBoxHtml}
          ${bcPillsHtml}
          ${portionNoteHtml}
          ${themeHtml}
          ${porkAlertHtml}
        </td>
        <td class="col-mains">${mainsHtml}</td>
        <td class="col-sides">${sidesHtml}</td>
      </tr>
    `;
  }

  function renderDailyView(restaurants) {
    const day = state.selectedView;
    const safeRests = [];
    const porkRests = [];

    for (const r of restaurants) {
      const dayData = r.days?.[day];
      if (restaurantHasPork(dayData)) {
        porkRests.push(r);
      } else {
        safeRests.push(r);
      }
    }

    safeRests.sort((a, b) => restaurantBcScore(b, day) - restaurantBcScore(a, day));
    porkRests.sort((a, b) => restaurantBcScore(b, day) - restaurantBcScore(a, day));

    document.getElementById("safe-table-title").textContent = `Pork-Free Main Courses — ${day}`;
    document.getElementById("pork-table-title").textContent = `Restaurants Serving Pork in Main Courses — ${day}`;
    document.getElementById("safe-count-badge").textContent = `${safeRests.length} restaurant${safeRests.length === 1 ? "" : "s"}`;
    document.getElementById("pork-count-badge").textContent = `${porkRests.length} restaurant${porkRests.length === 1 ? "" : "s"}`;

    const safeBody = document.getElementById("safe-table-body");
    safeBody.innerHTML = safeRests.length
      ? safeRests.map((r) => renderRestaurantRow(r, r.days?.[day], false)).join("")
      : `<tr><td colspan="3" class="empty-row-cell">No pork-free restaurants listed for ${esc(day)}.</td></tr>`;

    const porkBody = document.getElementById("pork-table-body");
    porkBody.innerHTML = porkRests.length
      ? porkRests.map((r) => renderRestaurantRow(r, r.days?.[day], true)).join("")
      : `<tr><td colspan="3" class="empty-row-cell">Great news! No restaurants serve pork in main courses on ${esc(day)}.</td></tr>`;
  }

  function renderWeeklyMatrix(restaurants) {
    const table = document.getElementById("weekly-matrix");
    const head = `
      <thead>
        <tr>
          <th style="width: 210px;">Restaurant</th>
          ${WEEKDAYS.map((d) => `<th>${esc(d)}</th>`).join("")}
        </tr>
      </thead>
    `;

    const rows = restaurants
      .map((r) => {
        const cells = WEEKDAYS.map((d) => {
          const dayData = r.days?.[d];
          const hasPork = restaurantHasPork(dayData);
          const mains = (dayData?.dishes || [])
            .filter((x) => x.is_main_course)
            .slice()
            .sort((a, b) => mainPriorityRank(a) - mainPriorityRank(b));
          const badge = hasPork
            ? `<span class="matrix-status pork">Pork in Mains</span>`
            : `<span class="matrix-status safe">Pork-Free Mains</span>`;
          const listHtml = mains
            .map((m) => {
              const pBadge = isPorkTrigger(m) ? " (PORK)" : "";
              const bcPrefix = !isPorkTrigger(m)
                ? isBeefDish(m) && isChickenDish(m)
                  ? "🥩🍗 "
                  : isBeefDish(m)
                  ? "🥩 "
                  : isChickenDish(m)
                  ? "🍗 "
                  : ""
                : "";
              const liClass = isPorkTrigger(m)
                ? "pork-li"
                : isBeefDish(m)
                ? "beef-li"
                : isChickenDish(m)
                ? "chicken-li"
                : "";
              const limit = m.portion_limit ? ` [${m.portion_limit}]` : "";
              const exBadge = m.excellent_meat_choice ? ` <span class="matrix-excellent-tag">EXCELLENT CHOICE</span>` : "";
              return `<li class="${liClass}">${bcPrefix}${esc(m.title_en)}${esc(limit)}${esc(pBadge)}${exBadge}</li>`;
            })
            .join("");

          return `
            <td class="matrix-cell" data-jump-day="${esc(d)}">
              ${badge}
              <ul class="matrix-dish-list">${listHtml || "<li>No mains listed</li>"}</ul>
            </td>
          `;
        }).join("");

        return `
          <tr>
            <td>
              <a class="rest-name" href="${esc(r.url)}" target="_blank" rel="noopener noreferrer">${esc(r.name)} ↗</a>
              <div class="rest-meta"><span class="price-badge ${r.price_tier === "budget" ? "budget" : "over10"}">${esc(r.student_price)}</span></div>
            </td>
            ${cells}
          </tr>
        `;
      })
      .join("");

    table.innerHTML = head + `<tbody>${rows}</tbody>`;
  }

  function openDishModal(dishId) {
    const item = state.dishIndex.get(dishId);
    if (!item) return;
    const { dish, rest } = item;
    const modal = document.getElementById("dish-modal");
    const body = document.getElementById("modal-body");

    const hero = dish.image_url
      ? `<img class="modal-hero" src="${esc(dish.image_url)}" alt="${esc(dish.title_en)}" referrerpolicy="no-referrer" />`
      : "";

    const porkInfo =
      dish.pork_reasons && dish.pork_reasons.length
        ? `<div class="modal-section"><strong>Pork &amp; Meat Check</strong>${dish.pork_reasons.map((r) => `• ${esc(r)}`).join("<br>")}</div>`
        : `<div class="modal-section"><strong>Pork &amp; Meat Check</strong>No pork keywords found in dish title, allergens, or recipe ingredients.</div>`;

    const portionInfo = dish.portion_limit
      ? `<span class="pill pill-portion">🥩 ${esc(dish.portion_limit)}</span>`
      : "";

    const allergensHtml = dish.allergens_en
      ? `<div class="modal-section"><strong>Allergens</strong>${esc(dish.allergens_en)}</div>`
      : "";

    const ingredientsHtml = dish.ingredients_summary
      ? `<div class="modal-section"><strong>Recipe Ingredients (from restaurant feed)</strong>${esc(dish.ingredients_summary)}</div>`
      : "";

    const nutrientsHtml = dish.nutrients
      ? `<div class="modal-section"><strong>Nutrition</strong>${esc(dish.nutrients)}</div>`
      : "";

    body.innerHTML = `
      ${hero}
      <div class="modal-content">
        <div class="badge-row" style="margin-bottom: 6px;">
          <span class="pill pill-diet">${esc(dish.category)}</span>
          ${buildPorkBadge(dish)}
          ${portionInfo}
          <span class="pill pill-protein">${esc(dish.protein_type)}</span>
          ${(dish.diet_codes || []).map((c) => `<span class="pill pill-diet">${esc(c)}</span>`).join("")}
        </div>
        <h3 id="modal-title">${esc(dish.title_en)}</h3>
        <div class="modal-sub">
          ${dish.title_fi ? `Finnish: <em>${esc(dish.title_fi)}</em> • ` : ""}
          <strong>${esc(rest.name)}</strong> • ${esc(dish.price || rest.student_price)}
        </div>
        ${porkInfo}
        ${allergensHtml}
        ${ingredientsHtml}
        ${nutrientsHtml}
        <div class="modal-actions">
          <a class="btn-primary" href="${esc(dish.google_images_url)}" target="_blank" rel="noopener noreferrer">
            Search Real Photos on Google Images ↗
          </a>
          <a class="btn-outline" href="${esc(rest.url)}" target="_blank" rel="noopener noreferrer">
            Open Restaurant Official Page ↗
          </a>
        </div>
      </div>
    `;

    modal.classList.remove("hidden");
  }

  function render() {
    if (!state.data) return;
    state.dishIndex.clear();

    document.getElementById("week-badge").textContent = `Week: ${state.data.week_label || "Current"}`;
    document.getElementById("updated-badge").textContent = `Updated: ${state.data.fetched_at || "just now"}`;

    // Update active tab styling
    document.querySelectorAll("#day-tabs .day-tab").forEach((btn) => {
      const view = btn.getAttribute("data-view");
      btn.classList.toggle("active", view === state.selectedView);
      btn.classList.toggle("today-marker", view === state.todayWeekday);
    });

    const restaurants = state.data.restaurants || [];
    const errored = restaurants.filter((r) => r.status !== "ok");
    const errBanner = document.getElementById("error-banner");
    if (errored.length) {
      errBanner.classList.remove("hidden");
      errBanner.innerHTML = `<strong>Notice:</strong> Could not refresh ${errored
        .map((r) => `${esc(r.name)} (${esc(r.error)})`)
        .join("; ")}.`;
    } else {
      errBanner.classList.add("hidden");
    }

    const dailyEl = document.getElementById("daily-view");
    const weeklyEl = document.getElementById("weekly-view");

    if (state.selectedView === "WEEKLY") {
      dailyEl.classList.add("hidden");
      weeklyEl.classList.remove("hidden");
      renderWeeklyMatrix(restaurants);
    } else {
      weeklyEl.classList.add("hidden");
      dailyEl.classList.remove("hidden");
      renderDailyView(restaurants);
    }
  }

  async function loadMenus(forceRefresh = false) {
    const loadingEl = document.getElementById("loading-state");
    const refreshBtn = document.getElementById("refresh-btn");
    refreshBtn.disabled = true;
    if (!state.data) loadingEl.classList.remove("hidden");

    try {
      const apiUrl = forceRefresh ? "./api/menus?refresh=1" : "./api/menus";
      let resp = null;
      let isStaticMode = false;

      try {
        resp = await fetch(apiUrl);
        if (!resp.ok) resp = null;
      } catch (_) {
        resp = null;
      }

      if (!resp) {
        isStaticMode = true;
        const staticUrl = `./data/menus.json?t=${Date.now()}`;
        resp = await fetch(staticUrl);
      }

      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const json = await resp.json();
      if (!json || !Array.isArray(json.restaurants)) {
        throw new Error("Invalid menu payload");
      }

      state.data = json;
      state.isStaticMode = isStaticMode;
      loadingEl.classList.add("hidden");
      render();
    } catch (err) {
      loadingEl.classList.add("hidden");
      const errBanner = document.getElementById("error-banner");
      errBanner.classList.remove("hidden");
      errBanner.textContent = `Failed to load menu data: ${err.message}`;
    } finally {
      refreshBtn.disabled = false;
    }
  }

  // Event bindings
  document.getElementById("day-tabs").addEventListener("click", (e) => {
    const btn = e.target.closest(".day-tab");
    if (!btn) return;
    state.selectedView = btn.getAttribute("data-view");
    syncUrl(state.selectedView);
    render();
  });

  window.addEventListener("hashchange", () => {
    state.selectedView = getViewFromUrl();
    render();
  });

  document.getElementById("refresh-btn").addEventListener("click", () => {
    loadMenus(true);
  });

  document.addEventListener("click", (e) => {
    const dishEl = e.target.closest("[data-dish-id]");
    if (dishEl) {
      openDishModal(dishEl.getAttribute("data-dish-id"));
      return;
    }
    const jumpEl = e.target.closest("[data-jump-day]");
    if (jumpEl) {
      state.selectedView = jumpEl.getAttribute("data-jump-day");
      syncUrl(state.selectedView);
      render();
    }
  });

  document.getElementById("modal-close").addEventListener("click", () => {
    document.getElementById("dish-modal").classList.add("hidden");
  });

  document.getElementById("dish-modal").addEventListener("click", (e) => {
    if (e.target.id === "dish-modal") {
      document.getElementById("dish-modal").classList.add("hidden");
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      document.getElementById("dish-modal").classList.add("hidden");
    }
  });

  loadMenus(false);
})();
