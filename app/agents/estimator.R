# Fixed causal estimator (FIX_PLAN §3.1). Human-written: the AI never writes R.
#
# Input: the CSV at DATA_FILE_PATH, built by the SQL agent in this column order:
#   column 1 = treatment (0/1), column 2 = outcome (numeric),
#   any further columns = confounders.
# Output: exactly one JSON line on stdout. Nothing else is printed to stdout.
#
# Method: propensity-score matching (MatchIt, nearest neighbour) when there are
# confounders and the match balances them (max |SMD| < 0.1); otherwise a
# covariate-adjusted regression on the full data; with no confounders, a plain
# difference in means via lm.

df <- read.csv(Sys.getenv("DATA_FILE_PATH"), stringsAsFactors = FALSE, na.strings = "")
treat <- names(df)[1]
outcome <- names(df)[2]
confounders <- names(df)[-(1:2)]

df <- na.omit(df)
df[[treat]] <- as.integer(df[[treat]])
if (!all(df[[treat]] %in% c(0L, 1L))) stop("treatment is not binary")

rhs <- paste(c(treat, confounders), collapse = " + ")
outcome_formula <- as.formula(paste(outcome, "~", rhs))

method <- "unadjusted_lm"
data_used <- df
max_smd <- NA
overlap <- NA

if (length(confounders) > 0) {
  method <- "covariate_adjusted_lm"
  ps_formula <- as.formula(paste(treat, "~", paste(confounders, collapse = " + ")))

  # Positivity: share of units whose propensity lies in the range both groups
  # share. Its own logistic model (the one MatchIt uses by default), so the
  # overlap gate never depends on matching succeeding.
  overlap <- tryCatch({
    ps <- fitted(glm(ps_formula, family = binomial, data = df))
    tr <- df[[treat]] == 1
    lo <- max(min(ps[tr]), min(ps[!tr]))
    hi <- min(max(ps[tr]), max(ps[!tr]))
    mean(ps >= lo & ps <= hi)
  }, error = function(e) NA)

  matched <- tryCatch({
    suppressPackageStartupMessages(library(MatchIt))
    m <- matchit(ps_formula, data = df, method = "nearest")
    s <- summary(m)$sum.matched
    list(data = match.data(m), smd = max(abs(s[, "Std. Mean Diff."]), na.rm = TRUE))
  }, error = function(e) NULL)

  # Balance gate: only trust the matched estimate if matching balanced the groups.
  if (!is.null(matched) && is.finite(matched$smd) && matched$smd < 0.1) {
    method <- "psm_matchit_lm"
    data_used <- matched$data
    max_smd <- matched$smd
  }
}

model <- lm(outcome_formula, data = data_used)
co <- summary(model)$coefficients
if (!(treat %in% rownames(co))) stop("treatment coefficient missing")

num_or_null <- function(x) if (is.na(x)) "null" else sprintf("%.6f", x)
cat(sprintf(
  '{"p_value": %.10g, "ate": %.10f, "std_error": %.10f, "outcome_sd": %.10f, "method": "%s", "n_used": %d, "max_smd": %s, "overlap": %s}\n',
  co[treat, "Pr(>|t|)"], co[treat, "Estimate"], co[treat, "Std. Error"],
  sd(df[[outcome]]), method, nrow(data_used), num_or_null(max_smd), num_or_null(overlap)
))
