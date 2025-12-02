import QuantLib as ql

# ===== 1. Input Parameters =====
valuation_date = ql.Date(14, 11, 2025)
maturity = ql.Date(17, 9, 2030)
face_value = 1000
price = 1002.5  # Current Dirty Price
accrued_interest_value = 5.5
clean_price = price - accrued_interest_value

# ===== Spread Configuration =====
# This is added to the Floating Rate (e.g., KeyRate + 1.5%)
spread = 0.015  # 1.5% spread

# ===== 2. Rate Data (Distinguishing Interest vs Inflation) =====

# A. INTEREST RATES (For calculating Nominal Coupons)
# These represent the market expectation of the Reference Rate (e.g., RUONIA/Key Rate)
interest_dates = [
    ql.Date(15, 11, 2025), ql.Date(15, 11, 2026), ql.Date(15, 11, 2027),
    ql.Date(15, 11, 2028), ql.Date(15, 11, 2029), ql.Date(15, 11, 2030)
]
interest_rates = [0.15, 0.14, 0.12, 0.10, 0.09, 0.08] # Example: High rates decreasing

# B. INFLATION RATES (For calculating Real YTM)
# These represent the expected CPI growth (Purchasing Power)
inflation_dates = [
    ql.Date(15, 11, 2025), ql.Date(15, 11, 2026), ql.Date(15, 11, 2027),
    ql.Date(15, 11, 2028), ql.Date(15, 11, 2029), ql.Date(15, 11, 2030)
]
inflation_rates = [0.08, 0.07, 0.06, 0.05, 0.04, 0.04] # Example: Moderate inflation

# ===== 3. QuantLib Settings =====
ql.Settings.instance().evaluationDate = valuation_date
calendar = ql.Russia()
day_counter = ql.ActualActual(ql.ActualActual.Bond)
curve_day_counter = ql.Actual365Fixed()

# ==============================================================================
# PART A: NOMINAL YTM (Based on Interest Rate + Spread)
# ==============================================================================

# 1. Build Interest Rate Curve (For Forecasting)
interest_curve = ql.ZeroCurve(
    interest_dates,
    interest_rates,
    curve_day_counter,
    calendar,
    ql.Linear(),
    ql.Compounded,
    ql.Annual
)
interest_curve.enableExtrapolation()
interest_handle = ql.YieldTermStructureHandle(interest_curve)

# 2. Create Index (Linked to Interest Curve)
index = ql.IborIndex(
    "ForecastIndex",
    ql.Period(ql.Quarterly),
    0,
    ql.RUBCurrency(),
    calendar,
    ql.ModifiedFollowing,
    False,
    curve_day_counter,
    interest_handle
)
index.addFixing(valuation_date, interest_rates[0])

# 3. Schedule
first_coupon_date = ql.Date(23, 12, 2025)
schedule = ql.Schedule(
    first_coupon_date, maturity, ql.Period(ql.Quarterly),
    calendar, ql.ModifiedFollowing, ql.ModifiedFollowing,
    ql.DateGeneration.Backward, False
)

# 4. Create Floating Rate Bond
# Note: We pass [spread] to the constructor.
# Coupon = (Index_Rate + Spread)
bond = ql.FloatingRateBond(
    0,                     # settlementDays
    face_value,            # faceAmount
    schedule,              # schedule
    index,                 # index
    day_counter,           # accrualDayCounter
    ql.ModifiedFollowing,  # paymentConvention
    0,                     # fixingDays
    [1.0],                 # gearings
    [spread]               # spreads (The fixed add-on)
)

# 5. Attach Pricing Engine (Projects future coupons using Interest Curve)
bond.setPricingEngine(ql.DiscountingBondEngine(interest_handle))

# 6. Calculate Nominal YTM
bond_price_clean_ql = ql.BondPrice(clean_price / face_value * 100, ql.BondPrice.Clean)
nominal_ytm = bond.bondYield(
    bond_price_clean_ql,
    day_counter,
    ql.Compounded,
    ql.Monthly
)

# ==============================================================================
# PART B: REAL YTM (Nominal Flows Deflated by Inflation)
# ==============================================================================

# 1. Build Inflation Curve
observation_lag = ql.Period(1, ql.Months)
frequency = ql.Monthly
inflation_day_counter = ql.Actual365Fixed()
cpi_interpolation = ql.CPI.Flat
bdc = ql.ModifiedFollowing

region = ql.CustomRegion("Russia", "RU")
temp_inflation_index = ql.ZeroInflationIndex(
    "RUCPI", region, False, frequency, observation_lag, ql.RUBCurrency()
)
# Base Fixing (Arbitrary 100 base)
base_cpi_date = valuation_date - observation_lag
temp_inflation_index.addFixing(base_cpi_date, 100.0)

# Helpers for Inflation Curve
helpers = []
for d, r in zip(inflation_dates, inflation_rates):
    helper = ql.ZeroCouponInflationSwapHelper(
        ql.QuoteHandle(ql.SimpleQuote(r)),
        observation_lag,
        d,
        calendar,
        bdc,
        inflation_day_counter,
        temp_inflation_index,
        cpi_interpolation,
        ql.YieldTermStructureHandle(ql.FlatForward(valuation_date, 0.0, inflation_day_counter))
    )
    helpers.append(helper)

# Construct Inflation Curve
inflation_ts = ql.PiecewiseZeroInflation(
    valuation_date,
    temp_inflation_index.lastFixingDate(),
    frequency,
    inflation_day_counter,
    helpers
)
inflation_ts.enableExtrapolation()
inflation_handle = ql.ZeroInflationTermStructureHandle(inflation_ts)

# Final Inflation Index
inflation_index = ql.ZeroInflationIndex(
    "RUCPI", region, False, frequency, observation_lag, ql.RUBCurrency(), inflation_handle
)

# 2. Adjust Cashflows
# We take the coupons calculated in Part A (which include the Spread)
# and divide them by the Inflation Index growth.
nominal_cashflows = bond.cashflows()
adjusted_leg = []
base_fixing = inflation_index.fixing(valuation_date, True)

for cf in nominal_cashflows:
    cf_date = cf.date()
    if cf_date <= valuation_date:
        continue
    
    # This amount includes (Interest_Rate + Spread)
    nominal_amount = cf.amount()
    
    # Calculate Purchasing Power Deflator
    # If Inflation goes up, Fixing goes up, Deflator goes down
    fixing = inflation_index.fixing(cf_date, True)
    deflator = base_fixing / fixing
    
    adjusted_amount = nominal_amount * deflator
    adjusted_cf = ql.SimpleCashFlow(adjusted_amount, cf_date)
    adjusted_leg.append(adjusted_cf)

# 3. Create Real Bond container
adjusted_bond = ql.Bond(
    0, calendar, face_value, maturity, ql.Date(), adjusted_leg
)

# 4. Calculate Real YTM
bond_price_dirty_ql = ql.BondPrice(price / face_value * 100, ql.BondPrice.Dirty)
real_ytm = adjusted_bond.bondYield(
    bond_price_dirty_ql,
    day_counter,
    ql.Compounded,
    ql.Monthly
)

# ===== Output Results =====
print(f"Date: {valuation_date}")
print(f"Price (Dirty): {price:.2f}")
print(f"Spread: {spread*100:.2f}%")
print("-" * 50)
print(f"Forecast Interest Rate (Avg): {sum(interest_rates)/len(interest_rates)*100:.2f}%")
print(f"Forecast Inflation Rate (Avg): {sum(inflation_rates)/len(inflation_rates)*100:.2f}%")
print("-" * 50)
print(f"Nominal YTM (Yield in Rubles):       {nominal_ytm * 100:.2f}%")
print(f"Real YTM (Yield in Purchasing Power): {real_ytm * 100:.2f}%")

# Optional: Print first few coupons to verify spread logic
print("-" * 50)
print("Projected Nominal Coupons (First 3):")
for i, cf in enumerate(bond.cashflows()):
    if i >= 3: break
    coupon = ql.as_coupon(cf)
    if coupon:
        print(f"  Date: {coupon.date()} | Rate: {coupon.rate()*100:.2f}% | Amount: {coupon.amount():.2f}")
