# commodity-portfolio-optimization
Quantitative power and gas portfolio analytics covering forward curves, valuation, market risk, stress testing and hedge optimisation using synthetic data.

## Stage Roadmap

Completed analytics releases include Stage 5A exposure persistence, Stage 5A.1
exposure generation, Stage 5B historical P&L replay, and Stage 5C historical
VaR and Expected Shortfall. Stage 5C.1 adds group-level risk coverage
classification without changing the historical VaR or Expected Shortfall
methods. Stage 5D adds parametric VaR and Expected Shortfall; Stage 5E and
later releases require separate approval.

## Stage 5D parametric risk

Stage 5D calculates one-day delta-normal VaR and Expected Shortfall for the
valued fixed-price-forward subset, in EUR and CHF at 95% and 99%. It uses the
782 paired Stage 5B scenarios, centred sample covariance, zero expected P&L,
and 96 commodity market/rank factors plus CHF-per-EUR FX. A separate
diagnostic reconciles exact CHF replay to linear P&L and commodity/FX
interaction; the interaction is not added to delta-normal risk.

`run_parametric_risk` in `commodity_analytics.parametric_risk` takes a new
parametric run ID, the four upstream run IDs, and a validated Stage 5D
configuration. Use a connection with foreign keys enabled and commit the
caller-owned transaction. Successful results retain Stage 5C.1 group coverage:
partial groups measure only supported contracts, and unsupported-active
groups report NULL risk rather than zero. A repeated successful execution
requires an explicit rerun version and reason. The methodology is educational
and uses synthetic data; later Stage 5 work is not included.

