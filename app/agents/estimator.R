# Fixed causal estimator (FIX_PLAN §3.1). Human-written: the AI never writes R.
#
# Input: the CSV at DATA_FILE_PATH, built by the SQL agent in this column order:
#   column 1 = treatment (0/1), column 2 = outcome (numeric),
#   any further columns = confounders.
# Output: exactly one JSON line on stdout. Nothing else is printed to stdout.
#
# Method: regression adjustment, i.e. lm(outcome ~ treatment + confounders) on all
# rows; with no confounders, a plain difference in means via the same lm. Numeric
# confounders enter as smooth curves, not straight lines: a straight line leaves part
# of a curved effect (say, spending that peaks in midlife) behind as false "effect",
# and more rows only make that look more certain (scripts/benchmark.py measures it).

df <- read.csv(Sys.getenv("DATA_FILE_PATH"), stringsAsFactors = FALSE, na.strings = "")
treat <- names(df)[1]
outcome <- names(df)[2]
confounders <- names(df)[-(1:2)]

df <- na.omit(df)
df[[treat]] <- as.integer(df[[treat]])
if (!all(df[[treat]] %in% c(0L, 1L))) stop("treatment is not binary")

# A natural spline (ships with R) that bends at the quartiles of the DISTINCT values:
# plain quartiles of a mostly-zero column are all zero, and the fit would crash.
# Columns with few values stay as they are.
term <- function(name) {
  if (is.numeric(df[[name]]) && length(unique(df[[name]])) > 10) {
    sprintf("splines::ns(%1$s, knots = quantile(unique(%1$s), 1:3 / 4))", name)
  } else {
    name
  }
}
rhs <- paste(c(treat, vapply(confounders, term, "")), collapse = " + ")
outcome_formula <- as.formula(paste(outcome, "~", rhs))

method <- "unadjusted_lm"
overlap <- NA

if (length(confounders) > 0) {
  method <- "covariate_adjusted_lm"

  # Positivity: share of units whose propensity (chance of being treated, from a
  # logistic model) lies in the range both groups share. The evaluator gates on it.
  overlap <- tryCatch({
    ps_formula <- as.formula(paste(treat, "~", paste(confounders, collapse = " + ")))
    ps <- fitted(glm(ps_formula, family = binomial, data = df))
    tr <- df[[treat]] == 1
    lo <- max(min(ps[tr]), min(ps[!tr]))
    hi <- min(max(ps[tr]), max(ps[!tr]))
    mean(ps >= lo & ps <= hi)
  }, error = function(e) NA)
}

model <- lm(outcome_formula, data = df)
co <- summary(model)$coefficients
if (!(treat %in% rownames(co))) stop("treatment coefficient missing")

num_or_null <- function(x) if (is.na(x)) "null" else sprintf("%.6f", x)
cat(sprintf(
  '{"p_value": %.10g, "ate": %.10f, "std_error": %.10f, "outcome_sd": %.10f, "method": "%s", "n_used": %d, "overlap": %s}\n',
  co[treat, "Pr(>|t|)"], co[treat, "Estimate"], co[treat, "Std. Error"],
  sd(df[[outcome]]), method, nrow(df), num_or_null(overlap)
))
