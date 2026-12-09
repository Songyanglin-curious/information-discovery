(expectedUrl, trustedOrigins) => {
    if (location.href !== expectedUrl || document.readyState === "loading") {
        return {error: "changed"};
    }

    const text = (scope, selector) => scope.querySelector(selector)?.innerText.trim() || null;
    const jobLink = (anchor) => {
        if (!anchor?.href) return null;
        const url = new URL(anchor.href);
        const match = url.pathname.match(/^\/job_detail\/([A-Za-z0-9_-]+)\.html$/);
        if (!trustedOrigins.includes(url.origin) || !match) return null;
        return {id: match[1], url: url.origin + url.pathname};
    };

    const cards = [...document.querySelectorAll("li.job-card-box")];
    const jobs = new Map();
    let selectedId = null;
    for (const card of cards) {
        const link = jobLink(card.querySelector("a.job-name"));
        const title = text(card, "a.job-name");
        if (!link || !title) return {error: "unrecognized"};
        if (card.closest(".job-card-wrap")?.classList.contains("active")) selectedId = link.id;
        if (jobs.has(link.id)) continue;

        const salary = text(card, ".job-salary");
        const encoded = salary && /\p{Co}/u.test(salary);
        jobs.set(link.id, {
            ...link, title,
            company: text(card, ".job-card-footer .boss-name"),
            location: text(card, ".job-card-footer .company-location"),
            tags: [...card.querySelectorAll(".tag-list > li")].map(item => item.innerText.trim()).filter(Boolean),
            salary: encoded ? null : salary,
            salary_status: encoded ? "font_encoded" : salary ? "text" : "unavailable",
        });
    }

    if (jobs.size === 0) {
        const empty = text(document, ".job-list-box .empty-text, .job-list-box .job-empty, .job-list-box .no-data");
        if (!empty || !/暂无.*职位|没有找到.*职位|未找到.*职位/.test(empty)) return {error: "unrecognized"};
    }

    const detail = document.querySelector(".job-detail-body");
    const detailLink = jobLink(detail?.querySelector("a.more-job-btn"));
    const description = detail && text(detail, "p.desc");
    const selectedDetail = selectedId && detailLink?.id === selectedId && description
        ? {job_id: selectedId, description} : null;
    return {jobs: [...jobs.values()], selected_detail: selectedDetail};
}
