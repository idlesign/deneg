(() => {
  "use strict";

  const english = {
    "deneg — Журнал личных финансов": "deneg — Personal finance ledger",
    "deneg — веб-журнал доходов, расходов и переводов для самостоятельной установки.": "deneg is a self-hosted web ledger for income, expenses, and transfers.",
    "К содержанию": "Skip to content",
    "Основная навигация": "Main navigation",
    "Возможности": "Features",
    "Установка": "Installation",
    "Язык": "Language",
    "Журнал личных финансов": "Personal finance ledger",
    "deneg — веб-приложение для учёта доходов, расходов и переводов. Устанавливается на ваш компьютер или сервер.": "deneg is a web app for recording income, expenses, and transfers. It runs on your own computer or server.",
    "Операции": "Operations",
    "Счета": "Accounts",
    "Статистика": "Statistics",
    "Последние операции": "Recent operations",
    "Пример журнала операций": "Example ledger",
    "Дата": "Date",
    "Описание": "Description",
    "Сумма": "Amount",
    "08.12": "Dec 8",
    "07.12": "Dec 7",
    "06.12": "Dec 6",
    "05.12": "Dec 5",
    "Продукты": "Groceries",
    "Оплата работы": "Paycheck",
    "Проезд": "Bus fare",
    "Перевод на накопительный счёт": "Transfer to savings",
    "−2 340": "−2,340",
    "+28 000": "+28,000",
    "5 000": "5,000",
    "Пример интерфейса с вымышленными данными": "Example interface with fictional data",
    "Операции и категории": "Operations and categories",
    "Журнал можно фильтровать по описанию, дате, счёту и сумме. Доходы и расходы группируются по вложенным категориям.": "Filter the ledger by description, date, account, or amount. Use nested categories to group income and expenses.",
    "Счета и переводы": "Accounts and transfers",
    "Двойная запись связывает остатки на счетах с журналом. Переводы между счетами не учитываются в доходах и расходах.": "Double-entry accounting ties each balance to the journal. Transfers between accounts are not counted as income or expenses.",
    "Сводка за период": "Period summary",
    "Суммы по категориям можно сравнить с тем же периодом месяц или год назад.": "See totals by category and compare them with the same period a month or a year earlier.",
    "Для установки нужны Linux с systemd, Python 3.12+,": "Installation requires Linux with systemd, Python 3.12+,",
    ", curl и sudo. По умолчанию используется SQLite, можно подключить PostgreSQL.": ", curl, and sudo. SQLite is the default; PostgreSQL is optional.",
    "Скопировать команду": "Copy command",
    "Команда скопирована.": "Command copied.",
    "Не удалось скопировать команду.": "Could not copy the command.",
    "Для установки из исходников добавьте": "To install from source, add",
    ". Для этой опции нужен gettext.": ". This option requires gettext.",
    "Запустите команду от обычного пользователя и следуйте её инструкциям.": "Run the command as your regular user and follow its instructions.",
    "Обновление:": "Updates:",
    "повторите ту же команду. База данных, настройки и пароли сохранятся.": "rerun the same command. It keeps the database, settings, and passwords.",
    "Полная инструкция, в том числе запуск без systemd": "Full installation guide, including running without systemd",
    "Импорт из GnuCash": "GnuCash import",
    "В пустую книгу можно импортировать учёт из XML-файла GnuCash, в том числе сжатого gzip. Обмен валют и операции с несколькими категориями не поддерживаются.": "Import a ledger from plain or gzipped GnuCash XML into an empty book. Currency exchanges and transactions split across several categories are not supported.",
    "Инструкция по импорту": "Import instructions",
    "Участие в разработке": "Contributing"
  };

  const textNodes = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    if (!node.parentElement.closest("script, style, pre, code")) {
      textNodes.push({ node, original: node.nodeValue });
    }
  }

  const attributes = [];
  const translatedAttributes = ["aria-label", "title", "data-copy-success", "data-copy-error"];
  const attributeSelector = translatedAttributes.map((name) => `[${name}]`).join(", ");
  document.querySelectorAll(attributeSelector).forEach((element) => {
    for (const name of translatedAttributes) {
      if (element.hasAttribute(name)) {
        attributes.push({ element, name, original: element.getAttribute(name) });
      }
    }
  });
  const description = document.querySelector("meta[name=description]");
  if (description) {
    attributes.push({ element: description, name: "content", original: description.content });
  }
  const originalTitle = document.title;

  function translateText(value, language) {
    if (language === "ru") return value;
    const normalized = value.trim().replace(/\s+/g, " ");
    if (!Object.hasOwn(english, normalized)) return value;
    const leading = value.match(/^\s*/)[0];
    const trailing = value.match(/\s*$/)[0];
    return `${leading}${english[normalized]}${trailing}`;
  }

  function applyLanguage(language, remember = false) {
    const selected = language === "ru" ? "ru" : "en";
    document.documentElement.lang = selected;
    textNodes.forEach(({ node, original }) => {
      node.nodeValue = translateText(original, selected);
    });
    attributes.forEach(({ element, name, original }) => {
      element.setAttribute(name, translateText(original, selected));
    });
    document.title = translateText(originalTitle, selected);
    document.querySelectorAll("[data-language]").forEach((button) => {
      button.setAttribute("aria-pressed", String(button.dataset.language === selected));
    });
    if (remember) {
      try {
        localStorage.setItem("deneg-language", selected);
      } catch {
        // The page still works when storage is unavailable.
      }
    }
  }

  const urlLanguage = new URLSearchParams(window.location.search).get("lang");
  let preferred = urlLanguage === "ru" || urlLanguage === "en" ? urlLanguage : null;
  try {
    preferred = preferred || localStorage.getItem("deneg-language");
  } catch {
    // Fall back to the browser language when storage is unavailable.
  }
  if (preferred !== "ru" && preferred !== "en") {
    preferred = (navigator.languages?.[0] || navigator.language || "en")
      .toLowerCase()
      .startsWith("ru") ? "ru" : "en";
  }

  document.querySelectorAll("[data-language]").forEach((button) => {
    button.addEventListener("click", () => applyLanguage(button.dataset.language, true));
  });
  applyLanguage(preferred);
})();
