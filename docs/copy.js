(() => {
  "use strict";

  const clipboard = navigator.clipboard;
  if (!clipboard?.writeText) return;

  const block = document.querySelector(".command-block");
  const command = block.querySelector("pre code");
  const button = block.querySelector(".copy-button");
  const status = block.querySelector(".copy-status");
  const copyIcon = button.textContent;
  let feedbackTimer;

  button.addEventListener("click", async () => {
    let copied;
    try {
      await clipboard.writeText(command.textContent);
      copied = true;
    } catch {
      copied = false;
    }

    clearTimeout(feedbackTimer);
    button.textContent = copied ? "✓" : "×";
    status.textContent = copied ? button.dataset.copySuccess : button.dataset.copyError;
    feedbackTimer = setTimeout(() => {
      button.textContent = copyIcon;
      status.textContent = "";
    }, 2000);
  });
  button.hidden = false;
})();
