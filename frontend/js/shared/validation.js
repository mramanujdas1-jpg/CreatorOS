// validation.js: form checks and error messages.
// Mark inputs in HTML with data attributes:
//   data-validate="required email"   which checks to run
//   data-min-length="8"              minimum length
//   data-match="#password"           must equal another field
//   data-error-id="role-error"       optional, id of the error element (default: <input id>-error)

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

function errorElementFor(input) {
  return document.getElementById(input.dataset.errorId || `${input.id}-error`);
}

export function showFieldError(input, message) {
  const errorElement = errorElementFor(input);
  input.setAttribute("aria-invalid", "true");
  if (errorElement) {
    errorElement.textContent = message;
    errorElement.hidden = false;
  }
}

export function clearFieldError(input) {
  const errorElement = errorElementFor(input);
  input.removeAttribute("aria-invalid");
  if (errorElement) {
    errorElement.textContent = "";
    errorElement.hidden = true;
  }
}

// Returns an error message, or an empty string when the field is valid.
export function checkField(input) {
  const checks = (input.dataset.validate || "").split(/\s+/).filter(Boolean);
  const label = input.dataset.label || "This field";
  const isChoice = input.type === "checkbox" || input.type === "radio";

  let value = input.value.trim();
  if (input.type === "checkbox") {
    value = input.checked ? "checked" : "";
  }
  if (input.type === "radio") {
    const group = input.form.querySelectorAll(`input[name="${input.name}"]`);
    value = Array.from(group).some((radio) => radio.checked) ? "checked" : "";
  }

  if (checks.includes("required") && !value) {
    return input.dataset.requiredMessage || `Enter ${label.toLowerCase()}.`;
  }
  if (isChoice || !value) return "";

  if (checks.includes("email") && !EMAIL_PATTERN.test(value)) {
    return "Enter a valid email address, like name@example.com.";
  }
  if (input.dataset.minLength && value.length < Number(input.dataset.minLength)) {
    return `Use at least ${input.dataset.minLength} characters.`;
  }
  if (input.dataset.match) {
    const other = document.querySelector(input.dataset.match);
    if (other && other.value !== input.value) return "The two passwords do not match.";
  }
  return "";
}

// Checks every field in the form. Shows errors and returns { valid, firstInvalid }.
export function validateForm(form) {
  let firstInvalid = null;
  form.querySelectorAll("[data-validate]").forEach((input) => {
    const message = checkField(input);
    if (message) {
      showFieldError(input, message);
      if (!firstInvalid) firstInvalid = input;
    } else {
      clearFieldError(input);
    }
  });
  return { valid: firstInvalid === null, firstInvalid };
}
