/**
 * Checks for the sign-up and log-in forms, run in the browser so a mistake shows beside its
 * field before anything is sent. They mirror the server's (backend/app/accounts.py and
 * backend/app/passwords.py), which still has the final say: it also refuses passwords known
 * from data breaches.
 */

export const MIN_PASSWORD = 8; // MIN_LENGTH in backend/app/passwords.py
export const MAX_PASSWORD = 128;
export const MAX_NAME = 80;
export const CODE_LENGTH = 6;

const LABEL = "[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?";
// EMAIL_PATTERN in backend/app/accounts.py: one address, no spaces, control characters or brackets.
const EMAIL = new RegExp(
  `^[^@\\s\\x00-\\x1f\\x7f<>()\\[\\],;:"\\\\]{1,64}@${LABEL}(?:\\.${LABEL})+$`,
);

/** A character that isn't a letter, a digit or a space: punctuation or a symbol (is_special in
 * backend/app/passwords.py). Accented letters are letters. */
const SPECIAL = /[^\p{L}\p{N}\s]/u;

/** Characters as the server counts them: NFKC-normalized code points. */
const length = (value: string) => [...value.normalize("NFKC")].length;

export function nameProblem(name: string): string | null {
  const value = name.trim();
  if (!value) return "Enter your name.";
  if (length(value) > MAX_NAME)
    return `Use at most ${MAX_NAME} characters for your name.`;
  return null;
}

export function emailProblem(email: string): string | null {
  const value = email.trim().toLowerCase();
  if (!value) return "Enter your email address.";
  if (!EMAIL.test(value))
    return "Enter an email address, like jane@example.com.";
  return null;
}

/** For signing in: any password the account might have, so only that one was typed. */
export function passwordProblem(password: string): string | null {
  return password ? null : "Enter your password.";
}

/** For a new password: the server's quick checks (problem_with in backend/app/passwords.py). */
export function newPasswordProblem(
  password: string,
  email: string,
): string | null {
  if (!password) return "Enter a password.";
  const value = password.normalize("NFKC");
  if (length(value) < MIN_PASSWORD)
    return `Use at least ${MIN_PASSWORD} characters.`;
  if (length(value) > MAX_PASSWORD)
    return `Use at most ${MAX_PASSWORD} characters.`;
  if (!value.trim()) return "The password can't be only spaces.";
  const address = email.trim().toLowerCase();
  const lowered = value.trim().toLowerCase();
  if (address && (lowered === address || lowered === address.split("@")[0])) {
    return "Don't use your email address as your password.";
  }
  if (new Set(value).size < 3)
    return "That password is too easy to guess. Try a few unrelated words.";
  if (!SPECIAL.test(value))
    return "Include at least 1 special character, like ! # or ?.";
  return null;
}

export function codeProblem(code: string): string | null {
  const value = code.replace(/[\s-]/g, "");
  if (!value) return "Enter the 6-digit code from the email.";
  if (!new RegExp(`^\\d{${CODE_LENGTH}}$`).test(value))
    return `The code is ${CODE_LENGTH} digits.`;
  return null;
}

export interface PasswordRule {
  label: string;
  met: boolean;
}

/** The rules a new password must meet, each met or not, for the checklist shown while it's typed.
 * Together they match newPasswordProblem (the length cap is kept by the field itself). Nothing
 * counts as met until something is typed. */
export function passwordRules(password: string, email: string): PasswordRule[] {
  const value = password.normalize("NFKC");
  const typed = value.length > 0;
  const address = email.trim().toLowerCase();
  const lowered = value.trim().toLowerCase();
  const isEmail =
    !!address && (lowered === address || lowered === address.split("@")[0]);
  return [
    {
      label: `At least ${MIN_PASSWORD} characters`,
      met: length(value) >= MIN_PASSWORD,
    },
    {
      label: "At least 3 different characters",
      met: !!value.trim() && new Set(value).size >= 3,
    },
    {
      label: "At least 1 special character (like ! # ?)",
      met: SPECIAL.test(value),
    },
    { label: "Not your email address", met: typed && !isEmail },
  ];
}

/** The password typed a second time, to catch a typo before it becomes the password. */
export function retypeProblem(
  password: string,
  retyped: string,
): string | null {
  if (!retyped) return "Type the password again.";
  if (retyped !== password) return "The passwords don't match.";
  return null;
}
