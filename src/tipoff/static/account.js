// Your account: a new password, and leaving.

import { $, api, setText } from "./tools.js";

let email = "";

export function showAccount(state) {
  email = state.account?.email ?? "";
  setText($("account-email"), email);
}

export function startAccount() {
  $("new-password").addEventListener("click", async () => {
    $("new-password").disabled = true;
    try {
      await api("POST", "/api/join", { email });
      setText($("link-sent"), `Sent to ${email}. It works for an hour.`);
    } catch (problem) {
      setText($("link-sent"), problem.message);
    }
    $("new-password").disabled = false;
  });

  $("delete-account").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.target;
    try {
      await api("DELETE", "/api/account", { password: form.password.value });
      location.replace("/");
    } catch (problem) {
      $("not-deleted").hidden = false;
      setText($("not-deleted"), problem.message);
      form.password.select();
    }
  });
}
