import { BRAND } from "../../lib/brandConfig";

const VARIANT_CLASS = {
  sidebar: "h-11 w-auto max-w-[13.5rem] object-contain object-left",
  login: "h-16 w-auto max-w-sm object-contain",
  splash: "h-20 w-auto max-w-md object-contain",
  header: "h-9 w-auto max-w-[11rem] object-contain",
};

/**
 * Kingdom of Chess wordmark. The asset is orange and blue on black, so it
 * sits on a black plate instead of being inverted.
 */
export default function BrandLogo({
  variant = "sidebar",
  className = "",
  darkBackground = false,
  testId,
}) {
  const src = BRAND.logoUrl;

  if (!src) {
    return (
      <span
        className={`font-serif font-bold tracking-wider ${darkBackground ? "text-white" : ""} ${className}`.trim()}
        data-testid={testId}
      >
        {BRAND.name}
      </span>
    );
  }

  return (
    <span className="inline-flex max-w-full items-center rounded-xl bg-black px-2.5 py-1.5">
      <img
        src={src}
        alt={BRAND.logoAlt}
        className={`${VARIANT_CLASS[variant] || VARIANT_CLASS.sidebar} ${className}`.trim()}
        data-testid={testId}
      />
    </span>
  );
}
