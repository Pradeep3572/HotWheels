document.addEventListener("DOMContentLoaded", () => {
  // Login page tabs
  const tabButtons = document.querySelectorAll(".tab-btn[data-tab]");
  const panels = document.querySelectorAll(".auth-panel[data-panel]");
  if (tabButtons.length && panels.length) {
    tabButtons.forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.getAttribute("data-tab");
        tabButtons.forEach((b) => b.classList.toggle("active", b === btn));
        panels.forEach((p) =>
          p.classList.toggle("active", p.getAttribute("data-panel") === target)
        );
      });
    });
  }

  // Copy Admin UPI ID on checkout
  const copyBtn = document.getElementById("copy-upi-btn");
  if (copyBtn) {
    copyBtn.addEventListener("click", async () => {
      const upi = copyBtn.getAttribute("data-upi") || "";
      try {
        await navigator.clipboard.writeText(upi);
        copyBtn.textContent = "Copied!";
        setTimeout(() => {
          copyBtn.textContent = "Copy";
        }, 1800);
      } catch {
        copyBtn.textContent = upi;
      }
    });
  }

  // Custom category toggle in Admin Add Product form
  const catSelect = document.querySelector("[data-custom-toggle]");
  if (catSelect) {
    const targetId = catSelect.getAttribute("data-custom-toggle");
    const targetEl = document.getElementById(targetId);
    const customInput = targetEl ? targetEl.querySelector("input") : null;
    const syncCustomCat = () => {
      if (!targetEl) return;
      const isCustom = catSelect.value === "__custom__";
      targetEl.classList.toggle("hidden", !isCustom);
      if (customInput) customInput.required = isCustom;
    };
    catSelect.addEventListener("change", syncCustomCat);
    syncCustomCat();
  }

  // Pre-booking toggle in Admin Add Product form
  const prebookCheck = document.getElementById("is-prebook-checkbox");
  const prebookWrap = document.getElementById("prebook-advance-wrap");
  const advanceInput = document.getElementById("prebook_advance_amount");
  if (prebookCheck && prebookWrap) {
    const syncPrebook = () => {
      const active = prebookCheck.checked;
      prebookWrap.classList.toggle("hidden", !active);
      if (advanceInput) advanceInput.required = active;
    };
    prebookCheck.addEventListener("change", syncPrebook);
    syncPrebook();
  }

  // Amazon/Flipkart style product media gallery switching + counter + zoom
  const thumbs = document.querySelectorAll("#pdp-thumbs .thumb-btn");
  const mainImg = document.getElementById("pdp-main-img");
  const mainVid = document.getElementById("pdp-main-video");
  const counterLabel = document.getElementById("pdp-counter-label");
  const totalMedia = thumbs.length || 1;
  if (thumbs.length && mainImg && mainVid) {
    thumbs.forEach((btn) => {
      btn.addEventListener("click", () => {
        const type = btn.getAttribute("data-media-type");
        const src = btn.getAttribute("data-media-src");
        const idx = btn.getAttribute("data-media-idx") || "1";
        thumbs.forEach((t) => t.classList.remove("active"));
        btn.classList.add("active");
        if (counterLabel) {
          counterLabel.textContent = `View ${idx} of ${totalMedia}`;
        }

        if (type === "video") {
          mainImg.classList.add("hidden");
          mainImg.classList.remove("is-zoomed");
          mainVid.classList.remove("hidden");
          if (mainVid.getAttribute("src") !== src) {
            mainVid.setAttribute("src", src);
          }
          mainVid.play().catch(() => {});
        } else {
          mainVid.pause();
          mainVid.classList.add("hidden");
          mainImg.classList.remove("hidden");
          mainImg.classList.add("is-switching");
          mainImg.setAttribute("src", src);
          setTimeout(() => mainImg.classList.remove("is-switching"), 240);
        }
      });
    });
  }

  // PDP Zoom toggle & Share pill
  const pdpZoomBtn = document.getElementById("pdp-zoom-btn");
  if (pdpZoomBtn && mainImg) {
    pdpZoomBtn.addEventListener("click", () => {
      const zoomed = mainImg.classList.toggle("is-zoomed");
      pdpZoomBtn.classList.toggle("active", zoomed);
    });
  }

  const shareBtn = document.getElementById("pdp-share-btn");
  if (shareBtn) {
    shareBtn.addEventListener("click", async () => {
      const shareUrl = window.location.href;
      const shareTitle = document.title || "Mini Motors Market";
      const old = shareBtn.textContent;
      let done = false;

      if (navigator.share) {
        try {
          await navigator.share({ title: shareTitle, url: shareUrl });
          done = true;
          shareBtn.textContent = "SHARED!";
        } catch (err) {
          if (err && err.name === "AbortError") return;
        }
      }

      if (!done && navigator.clipboard && navigator.clipboard.writeText) {
        try {
          await navigator.clipboard.writeText(shareUrl);
          done = true;
          shareBtn.textContent = "LINK COPIED!";
        } catch {
          // Fall through to execCommand copy
        }
      }

      if (!done) {
        try {
          const tmp = document.createElement("textarea");
          tmp.value = shareUrl;
          tmp.setAttribute("readonly", "");
          tmp.style.position = "fixed";
          tmp.style.opacity = "0";
          document.body.appendChild(tmp);
          tmp.select();
          done = document.execCommand("copy");
          document.body.removeChild(tmp);
          shareBtn.textContent = done ? "LINK COPIED!" : shareUrl;
        } catch {
          window.prompt("Copy this product link:", shareUrl);
        }
      }

      setTimeout(() => {
        shareBtn.textContent = old;
      }, 1800);
    });
  }

  // PDP Quantity Stepper (- / +)
  const qtyInp = document.getElementById("pdp-qty");
  document.querySelectorAll(".stepper-btn[data-step]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (!qtyInp) return;
      const step = parseInt(btn.getAttribute("data-step") || "0", 10);
      const min = parseInt(qtyInp.getAttribute("min") || "1", 10);
      const max = parseInt(qtyInp.getAttribute("max") || "999", 10);
      const current = parseInt(qtyInp.value || "1", 10) || min;
      const next = Math.max(min, Math.min(max, current + step));
      qtyInp.value = String(next);
    });
  });

  // Mobile top-right search drawer toggle
  const mobSearchBtn = document.getElementById("mobile-search-toggle");
  const mobSearchDrawer = document.getElementById("mobile-search-drawer");
  const mobSearchInput = document.getElementById("mobile-search-input");
  if (mobSearchBtn && mobSearchDrawer) {
    mobSearchBtn.addEventListener("click", () => {
      const isHidden = mobSearchDrawer.classList.toggle("hidden");
      mobSearchBtn.setAttribute("aria-expanded", String(!isHidden));
      if (!isHidden && mobSearchInput) {
        mobSearchInput.focus();
      }
    });
  }

  // Collection / Brand page smooth dropdown filter toggle & auto-submit selects
  const colFilterBtn = document.getElementById("collection-filter-toggle");
  const colFilterDrawer = document.getElementById("collection-filter-drawer");
  if (colFilterBtn && colFilterDrawer) {
    colFilterBtn.addEventListener("click", () => {
      const isOpen = colFilterDrawer.classList.toggle("is-open");
      colFilterBtn.classList.toggle("is-active", isOpen);
      colFilterBtn.setAttribute("aria-expanded", String(isOpen));
    });
  }

  document.querySelectorAll('select[data-auto-submit="1"]').forEach((sel) => {
    sel.addEventListener("change", () => {
      if (sel.form) sel.form.submit();
    });
  });

  // User round avatar profile dropdown toggle
  const userMenuWrap = document.getElementById("user-menu-wrap");
  const userToggleBtn = document.getElementById("user-profile-toggle");
  const userDropdown = document.getElementById("user-profile-dropdown");
  if (userMenuWrap && userToggleBtn && userDropdown) {
    userToggleBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      const hidden = userDropdown.classList.toggle("hidden");
      userToggleBtn.setAttribute("aria-expanded", String(!hidden));
    });
    document.addEventListener("click", (e) => {
      if (!userMenuWrap.contains(e.target)) {
        userDropdown.classList.add("hidden");
        userToggleBtn.setAttribute("aria-expanded", "false");
      }
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        userDropdown.classList.add("hidden");
        userToggleBtn.setAttribute("aria-expanded", "false");
      }
    });
  }

  // Smooth cursor-tracking 3D card tilt (desktop pointer devices only, paused during horizontal scroll)
  if (window.matchMedia && window.matchMedia("(hover: hover) and (pointer: fine)").matches) {
    const tiltTargets = document.querySelectorAll(".mm-card, .brand-showcase-card, .mm-viewall-card");
    tiltTargets.forEach((card) => {
      let rafId = null;
      let targetTransform = "";
      const applyTilt = () => {
        card.style.transform = targetTransform;
        rafId = null;
      };
      card.addEventListener("mousemove", (e) => {
        const scrollerParent = card.closest(".mm-carousel-outer");
        if (scrollerParent && scrollerParent.classList.contains("is-scrolling")) {
          if (card.style.transform) {
            card.style.transform = "";
            card.classList.remove("is-tilting");
          }
          return;
        }
        const rect = card.getBoundingClientRect();
        if (!rect.width || !rect.height) return;
        const nx = (e.clientX - rect.left) / rect.width - 0.5;
        const ny = (e.clientY - rect.top) / rect.height - 0.5;
        const rotY = (nx * 7).toFixed(2);
        const rotX = (-ny * 7).toFixed(2);
        card.classList.add("is-tilting");
        targetTransform = `perspective(900px) rotateX(${rotX}deg) rotateY(${rotY}deg) scale3d(1.01, 1.01, 1)`;
        if (!rafId) rafId = requestAnimationFrame(applyTilt);
      });
      card.addEventListener("mouseleave", () => {
        if (rafId) {
          cancelAnimationFrame(rafId);
          rafId = null;
        }
        card.classList.remove("is-tilting");
        card.style.transform = "";
      });
    });
  }

  // Hero showcase banner crossfade (pauses when tab is backgrounded)
  const heroSlides = document.querySelectorAll("#hero-showcase .mm-hero-slide");
  if (heroSlides.length > 1) {
    let slideIdx = 0;
    setInterval(() => {
      if (document.hidden) return;
      heroSlides[slideIdx].classList.remove("is-active");
      slideIdx = (slideIdx + 1) % heroSlides.length;
      heroSlides[slideIdx].classList.add("is-active");
    }, 4500);
  }

  // Smooth horizontal carousel arrow buttons + mobile 3D wheel-curve effect
  const isTouchOrSmall = () =>
    window.innerWidth <= 860 ||
    (window.matchMedia && window.matchMedia("(hover: none)").matches);

  document.querySelectorAll(".mm-carousel-outer").forEach((wrap) => {
    const scroller = wrap.querySelector(".mm-carousel-scroller");
    if (!scroller) return;
    wrap.querySelectorAll(".mm-nav-arrow[data-scroll-dir]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const dir = parseInt(btn.getAttribute("data-scroll-dir") || "1", 10);
        const step = Math.max(280, Math.round(scroller.clientWidth * 0.78));
        scroller.scrollBy({ left: dir * step, behavior: "smooth" });
      });
    });

    const slots = scroller.querySelectorAll(".mm-card-slot");
    if (!slots.length) return;

    let wheelRaf = null;
    const updateWheelCurve = () => {
      wheelRaf = null;
      if (!isTouchOrSmall()) {
        slots.forEach((slot) => {
          if (slot.style.transform) {
            slot.style.transform = "";
            slot.style.opacity = "";
          }
        });
        return;
      }
      const sRect = scroller.getBoundingClientRect();
      if (!sRect.width) return;
      const center = sRect.left + sRect.width / 2;
      const denom = sRect.width * 0.68;

      slots.forEach((slot) => {
        const rect = slot.getBoundingClientRect();
        const cardCenter = rect.left + rect.width / 2;
        const rawNorm = (cardCenter - center) / denom;
        if (Math.abs(rawNorm) > 1.65) {
          return;
        }
        const norm = Math.max(-1.15, Math.min(1.15, rawNorm));
        const absN = Math.abs(norm);
        const clampedN = Math.min(1, absN);
        // Concave inward wheel curve: center dips inward while outer cards angle smoothly toward viewer
        const rotY = (-norm * 18).toFixed(2);
        const scale = (0.955 + clampedN * 0.035).toFixed(3);
        const transZ = (-((1 - clampedN) * 20)).toFixed(1);
        const opacity = (1 - Math.min(0.26, absN * 0.16)).toFixed(2);
        slot.style.transform = `perspective(900px) rotateY(${rotY}deg) scale(${scale}) translateZ(${transZ}px)`;
        slot.style.opacity = opacity;
      });
    };

    let scrollIdleTimer = null;
    const scheduleWheel = () => {
      wrap.classList.add("is-scrolling");
      if (scrollIdleTimer) clearTimeout(scrollIdleTimer);
      scrollIdleTimer = setTimeout(() => {
        wrap.classList.remove("is-scrolling");
      }, 150);
      if (isTouchOrSmall() && !wheelRaf) {
        wheelRaf = requestAnimationFrame(updateWheelCurve);
      }
    };

    scroller.addEventListener("scroll", scheduleWheel, { passive: true });
    window.addEventListener("resize", () => {
      if (!wheelRaf) wheelRaf = requestAnimationFrame(updateWheelCurve);
    }, { passive: true });
    updateWheelCurve();
  });

  // Scale bottom-sheet / modal selector (Image 3 reference UI)
  document.querySelectorAll("[data-open-sheet]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.getAttribute("data-open-sheet");
      const sheet = document.getElementById(id);
      if (sheet) sheet.classList.remove("hidden");
    });
  });

  document.querySelectorAll("[data-close-sheet]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.getAttribute("data-close-sheet");
      const sheet = document.getElementById(id);
      if (sheet) sheet.classList.add("hidden");
    });
  });

  document.querySelectorAll(".sheet-backdrop").forEach((backdrop) => {
    backdrop.addEventListener("click", (e) => {
      if (e.target === backdrop) backdrop.classList.add("hidden");
    });
  });

  document.querySelectorAll("input[name='scale'][data-scale-target]").forEach((radio) => {
    radio.addEventListener("change", () => {
      const lbl = document.getElementById(radio.getAttribute("data-scale-target"));
      const customWrap = document.getElementById(radio.getAttribute("data-custom-scale"));
      if (lbl) lbl.textContent = radio.value;
      if (customWrap) {
        const isOther = radio.value === "Other";
        customWrap.classList.toggle("hidden", !isOther);
        const inp = customWrap.querySelector("input");
        if (inp) inp.required = isOther;
      }
      const parentSheet = radio.closest(".sheet-backdrop");
      if (parentSheet && radio.value !== "Other") {
        parentSheet.classList.add("hidden");
      }
    });
  });

  // Live unit profit preview when adding a car
  const sellInp = document.querySelector(".input-profit-sell");
  const costInp = document.querySelector(".input-profit-cost");
  const profitPreview = document.getElementById("add-profit-preview");
  if (sellInp && costInp && profitPreview) {
    const updateProfitPreview = () => {
      const sell = parseFloat(sellInp.value);
      const cost = parseFloat(costInp.value || "0");
      if (!Number.isNaN(sell)) {
        const profit = sell - (Number.isNaN(cost) ? 0 : cost);
        profitPreview.textContent = `Profit per car: ₹${profit.toFixed(2)} (Sell ₹${sell.toFixed(2)} − Cost ₹${(Number.isNaN(cost) ? 0 : cost).toFixed(2)})`;
      } else {
        profitPreview.textContent = "Enter selling & cost price to preview unit profit.";
      }
    };
    sellInp.addEventListener("input", updateProfitPreview);
    costInp.addEventListener("input", updateProfitPreview);
  }

  // Bulk Drop: + Add Car, Remove Car, Custom Category/Scale, & Live Counter
  const bulkContainer = document.getElementById("bulk-cars-container");
  const bulkAddBtn = document.getElementById("bulk-add-car-btn");
  const bulkCountLbl = document.getElementById("bulk-count-label");
  if (bulkContainer && bulkAddBtn) {
    const syncBulkCards = () => {
      const cards = bulkContainer.querySelectorAll(".bulk-car-item");
      cards.forEach((card, idx) => {
        card.setAttribute("data-bulk-idx", String(idx));
        const title = card.querySelector(".bulk-car-title");
        if (title) title.textContent = `Car #${idx + 1}`;
        const removeBtn = card.querySelector(".bulk-remove-btn");
        if (removeBtn) removeBtn.classList.toggle("hidden", cards.length === 1);
        const photoInp = card.querySelector(".bulk-photo-input");
        if (photoInp) photoInp.setAttribute("name", `bulk_images_${idx}`);
      });
      if (bulkCountLbl) {
        bulkCountLbl.textContent = `${cards.length} car${cards.length === 1 ? "" : "s"} ready to push live`;
      }
    };

    bulkContainer.addEventListener("change", (e) => {
      const target = e.target;
      if (!(target instanceof HTMLElement)) return;
      const card = target.closest(".bulk-car-item");
      if (!card) return;
      if (target.classList.contains("bulk-cat-select")) {
        const customCat = card.querySelector(".bulk-custom-cat");
        if (customCat) {
          const isCust = target.value === "__custom__";
          customCat.classList.toggle("hidden", !isCust);
          customCat.required = isCust;
        }
      }
      if (target.classList.contains("bulk-scale-select")) {
        const customScale = card.querySelector(".bulk-custom-scale");
        if (customScale) {
          const isOther = target.value === "Other";
          customScale.classList.toggle("hidden", !isOther);
          customScale.required = isOther;
        }
      }
    });

    bulkContainer.addEventListener("click", (e) => {
      const btn = e.target instanceof HTMLElement ? e.target.closest(".bulk-remove-btn") : null;
      if (!btn) return;
      const card = btn.closest(".bulk-car-item");
      if (card && bulkContainer.querySelectorAll(".bulk-car-item").length > 1) {
        card.remove();
        syncBulkCards();
      }
    });

    bulkAddBtn.addEventListener("click", () => {
      const first = bulkContainer.querySelector(".bulk-car-item");
      if (!first) return;
      const clone = first.cloneNode(true);
      clone.querySelectorAll("input").forEach((inp) => {
        if (inp.type === "file") {
          inp.value = "";
        } else if (inp.name === "bulk_quantity") {
          inp.value = "1";
        } else if (inp.name === "bulk_max_per_user") {
          inp.value = "0";
        } else if (inp.name === "bulk_year") {
          inp.value = "2025";
        } else if (inp.name === "bulk_series") {
          inp.value = "Mainline";
        } else if (inp.name === "bulk_color") {
          inp.value = "Flame Red";
        } else {
          inp.value = "";
        }
      });
      clone.querySelectorAll(".bulk-custom-cat, .bulk-custom-scale").forEach((el) => {
        el.classList.add("hidden");
        el.required = false;
      });
      bulkContainer.appendChild(clone);
      syncBulkCards();
    });

    syncBulkCards();
  }

  // Toggle Delhivery tracking & reason inputs on Admin Transactions status dropdown
  document.querySelectorAll(".status-action-form").forEach((form) => {
    const select = form.querySelector(".order-status-select");
    const trackInput = form.querySelector(".tracking-input");
    const reasonInput = form.querySelector(".reason-input");
    if (!select) return;
    const syncFields = () => {
      const val = select.value;
      if (trackInput) {
        trackInput.classList.toggle("hidden", val !== "Approved");
      }
      if (reasonInput) {
        const showReason = val === "Rejected" || val === "Cancelled" || val === "Hold";
        reasonInput.classList.toggle("hidden", !showReason);
      }
    };
    select.addEventListener("change", syncFields);
    syncFields();
  });

  // In-page Single Drop / Bulk Drop mode switcher on Add Car page
  const singlePanel = document.getElementById("single-drop-panel");
  const bulkPanel = document.getElementById("bulk-drop-panel");
  document.querySelectorAll("[data-drop-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mode = btn.getAttribute("data-drop-mode");
      if (!singlePanel || !bulkPanel) return;
      const isBulk = mode === "bulk";
      singlePanel.classList.toggle("hidden", isBulk);
      bulkPanel.classList.toggle("hidden", !isBulk);
      document.querySelectorAll("[data-drop-mode]").forEach((b) => {
        b.classList.toggle("active", b.getAttribute("data-drop-mode") === mode);
      });
      if (window.history && window.history.replaceState) {
        const url = new URL(window.location.href);
        url.searchParams.set("mode", mode);
        window.history.replaceState({}, "", url.toString());
      }
    });
  });

  // Quick Edit modal handler
  const qeModal = document.getElementById("quick-edit-modal");
  const qeForm = document.getElementById("quick-edit-form");
  if (qeModal && qeForm) {
    const qeSub = document.getElementById("qe-car-subtitle");
    const qePrice = document.getElementById("qe-price");
    const qeCost = document.getElementById("qe-cost-price");
    const qeQty = document.getElementById("qe-quantity");
    const qeMaxPerUser = document.getElementById("qe-max-per-user");
    const qeEta = document.getElementById("qe-eta");
    const qePo = document.getElementById("qe-po-deadline");

    document.querySelectorAll("[data-quick-edit]").forEach((btn) => {
      btn.addEventListener("click", () => {
        qeForm.action = btn.getAttribute("data-url") || "";
        if (qeSub) qeSub.textContent = btn.getAttribute("data-name") || "";
        if (qePrice) qePrice.value = btn.getAttribute("data-price") || "";
        if (qeCost) qeCost.value = btn.getAttribute("data-cost-price") || "";
        if (qeQty) qeQty.value = btn.getAttribute("data-quantity") || "0";
        if (qeMaxPerUser) qeMaxPerUser.value = btn.getAttribute("data-max-per-user") || "0";
        if (qeEta) qeEta.value = btn.getAttribute("data-eta") || "";
        if (qePo) qePo.value = btn.getAttribute("data-po-deadline") || "";
        qeModal.classList.remove("hidden");
      });
    });

    document.querySelectorAll("[data-close-quick-edit]").forEach((btn) => {
      btn.addEventListener("click", () => qeModal.classList.add("hidden"));
    });
    qeModal.addEventListener("click", (e) => {
      if (e.target === qeModal) qeModal.classList.add("hidden");
    });
  }

  // Prevent accidental double-click on checkout submit (backend also enforces idempotency)
  const checkoutForm = document.getElementById("checkout-form");
  const submitBtn = document.getElementById("submit-order-btn");
  if (checkoutForm && submitBtn) {
    checkoutForm.addEventListener("submit", () => {
      submitBtn.disabled = true;
      submitBtn.textContent = "Submitting Order...";
    });
  }

  // Login page switch-tab footer links & password show/hide toggle
  document.querySelectorAll("[data-switch-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.getAttribute("data-switch-tab");
      const targetTab = document.querySelector(`.tab-btn[data-tab="${target}"]`);
      if (targetTab) targetTab.click();
    });
  });

  document.querySelectorAll("[data-toggle-pass]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.getAttribute("data-toggle-pass");
      const inp = document.getElementById(id);
      if (!inp) return;
      inp.type = inp.type === "password" ? "text" : "password";
    });
  });

  // Live toast feedback helper for AJAX cart additions
  const showToast = (msg, isError = false) => {
    let toast = document.getElementById("mm-live-toast");
    if (!toast) {
      toast = document.createElement("div");
      toast.id = "mm-live-toast";
      toast.className = "mm-live-toast";
      document.body.appendChild(toast);
    }
    toast.textContent = msg;
    toast.classList.toggle("is-error", isError);
    toast.classList.add("is-visible");
    clearTimeout(toast._timer);
    toast._timer = setTimeout(() => toast.classList.remove("is-visible"), 1500);
  };

  const syncCartBadges = (count) => {
    const cartPill = document.querySelector(".cart-pill");
    let topBadge = document.getElementById("nav-cart-count");
    if (count > 0) {
      if (!topBadge && cartPill) {
        topBadge = document.createElement("span");
        topBadge.className = "badge-count";
        topBadge.id = "nav-cart-count";
        cartPill.appendChild(topBadge);
      }
      if (topBadge) topBadge.textContent = String(count);
    } else if (topBadge) {
      topBadge.remove();
    }

    const mobCartLink = document.querySelector('.mobile-bottom-nav a[href$="/cart"] .bnav-icon');
    if (mobCartLink) {
      let mobBadge = mobCartLink.querySelector(".bnav-badge");
      if (count > 0) {
        if (!mobBadge) {
          mobBadge = document.createElement("i");
          mobBadge.className = "bnav-badge";
          mobCartLink.appendChild(mobBadge);
        }
        mobBadge.textContent = String(count);
      } else if (mobBadge) {
        mobBadge.remove();
      }
    }
  };

  // AJAX + Add to Garage without page reload (all stock/limit/CSRF checks stay server-side)
  document.querySelectorAll(".add-cart-form").forEach((form) => {
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const btn = form.querySelector("button[type='submit']");
      if (!btn || btn.disabled) return;
      const oldText = btn.textContent;
      btn.disabled = true;
      btn.textContent = "Adding...";
      try {
        const res = await fetch(form.action, {
          method: "POST",
          body: new FormData(form),
          headers: { "X-Requested-With": "XMLHttpRequest" },
          credentials: "same-origin",
        });
        const data = await res.json();
        if (res.ok && data.ok) {
          btn.classList.add("is-added");
          btn.textContent = "✓ Added to Cart";
          syncCartBadges(data.cart_count || 0);
          showToast(data.message || "Added to cart");
        } else {
          btn.textContent = oldText;
          showToast((data && data.message) || "Could not add to cart", true);
        }
      } catch {
        form.submit();
      } finally {
        btn.disabled = false;
      }
    });
  });

  // Live Delivery Method calculation on checkout
  const deliveryGroup = document.getElementById("delivery-options-group");
  if (deliveryGroup) {
    const baseAmt = parseFloat(deliveryGroup.getAttribute("data-base-amount") || "0") || 0;
    const lblEl = document.getElementById("summary-delivery-label");
    const chgEl = document.getElementById("summary-delivery-charge");
    const totEl = document.getElementById("summary-payable-total");
    const upiAmtEl = document.getElementById("checkout-upi-amount");
    const syncDelivery = () => {
      const checked = deliveryGroup.querySelector('input[name="delivery_method"]:checked');
      if (!checked) return;
      const charge = parseFloat(checked.getAttribute("data-charge") || "0") || 0;
      const label = checked.getAttribute("data-label") || "Delivery";
      const total = Math.max(0, baseAmt + charge);
      if (lblEl) lblEl.textContent = `Delivery (${label})`;
      if (chgEl) chgEl.textContent = charge > 0 ? `₹${charge.toFixed(2)}` : "₹0.00 (Ship Later)";
      if (totEl) totEl.textContent = `₹${total.toFixed(2)}`;
      if (upiAmtEl) upiAmtEl.textContent = `₹${total.toFixed(2)}`;
    };
    deliveryGroup.addEventListener("change", syncDelivery);
    syncDelivery();
  }

  // 5-Minute Checkout Exclusive Stock Lock Countdown
  const timerBanner = document.getElementById("checkout-timer-banner");
  const timerRemain = document.getElementById("checkout-timer-remaining");
  if (timerBanner && timerRemain) {
    const expEpoch = parseInt(timerBanner.getAttribute("data-expires-epoch") || "0", 10);
    if (expEpoch > 0) {
      let released = false;
      const tick = () => {
        const left = expEpoch - Math.floor(Date.now() / 1000);
        if (left <= 0) {
          timerRemain.textContent = "00:00 (Expired)";
          timerBanner.classList.remove("flash-warning");
          timerBanner.classList.add("flash-danger");
          if (submitBtn) {
            submitBtn.disabled = true;
            submitBtn.textContent = "5-Min Reservation Expired";
          }
          if (!released) {
            released = true;
            const csrfInp = checkoutForm ? checkoutForm.querySelector('input[name="_csrf_token"]') : null;
            if (csrfInp) {
              const fd = new FormData();
              fd.append("_csrf_token", csrfInp.value);
              fetch("/checkout/release-expired", {
                method: "POST",
                body: fd,
                credentials: "same-origin",
              }).catch(() => {});
            }
          }
          return;
        }
        const mins = String(Math.floor(left / 60)).padStart(2, "0");
        const secs = String(left % 60).padStart(2, "0");
        timerRemain.textContent = `${mins}:${secs}`;
        setTimeout(tick, 1000);
      };
      tick();
    }
  }
});
