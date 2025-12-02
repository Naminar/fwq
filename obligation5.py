import QuantLib as ql

# ===== Исходные параметры =====
valuation_date = ql.Date(14, 11, 2025)  # сегодняшняя дата
maturity = ql.Date(17, 9, 2030)
coupon_rate = 0.03665 * 4  # 19.73 ₽ на 1000 ₽ номинала => 1.973% в месяц
face_value = 1000
price = 1002.5  # текущая рыночная цена (грязная)
accrued_interest_value = 22.2
clean_price = price - accrued_interest_value

# ===== Настройки QuantLib =====
ql.Settings.instance().evaluationDate = valuation_date
calendar = ql.Russia()
day_counter = ql.ActualActual(ql.ActualActual.Bond)

# Расписание купонов: с 23.12.2025 по maturity
first_coupon_date = ql.Date(23, 12, 2025)
schedule = ql.Schedule(
    first_coupon_date, maturity, ql.Period(ql.Quarterly),
    calendar, ql.Unadjusted, ql.Unadjusted,
    ql.DateGeneration.Backward, False
)

# ===== Создание облигации =====
bond = ql.FixedRateBond(
    settlementDays=0,
    faceAmount=face_value,
    schedule=schedule,
    coupons=[coupon_rate],
    paymentDayCounter=day_counter
)

# ===== Расчёт номинальной доходности (YTM) =====
bond_price = ql.BondPrice(clean_price / face_value * 100, ql.BondPrice.Clean)
ytm = bond.bondYield(
    bond_price,
    day_counter,
    ql.Compounded,
    ql.Monthly
)

# ===== Настройка инфляции для России =====
# Пример данных по инфляции (zero inflation rates). Замените на реальные данные.
# Даты должны охватывать период до maturity с экстраполяцией.
inflation_dates = [
    ql.Date(15, 11, 2025), ql.Date(15, 11, 2026), ql.Date(15, 11, 2027),
    ql.Date(15, 11, 2028), ql.Date(15, 11, 2029), ql.Date(15, 11, 2030)
]
# inflation_rates = [0.08, 0.047, 0.042, 0.05, 0.05, 0.05]  # Примерные значения
inflation_rates = [0.08, 0.08, 0.07, 0.06, 0.05, 0.05]  # Примерные значения

observation_lag = ql.Period(1, ql.Months)
frequency = ql.Monthly
interpolated = False  # Интерполяция индекса - используется только для cpi_interpolation
inflation_calendar = ql.Russia()
inflation_day_counter = ql.Actual365Fixed()
cpi_interpolation = ql.CPI.Flat if not interpolated else ql.CPI.Linear
bdc = ql.ModifiedFollowing

# Temporary index without curve
region = ql.CustomRegion("Russia", "RU")
temp_index = ql.ZeroInflationIndex(
    "RUCPI",
    region,
    False,  # revised
    frequency,
    observation_lag,
    ql.RUBCurrency()
)

# Add a base fixing to enable lastFixingDate
base_cpi_date = valuation_date - observation_lag
temp_index.addFixing(base_cpi_date, 100.0)  # Arbitrary base CPI value

# Create helpers
helpers = []
for d, r in zip(inflation_dates, inflation_rates):
    helper = ql.ZeroCouponInflationSwapHelper(
        ql.QuoteHandle(ql.SimpleQuote(r)),
        observation_lag,
        d,
        inflation_calendar,
        bdc,
        inflation_day_counter,
        temp_index,
        cpi_interpolation,
        ql.YieldTermStructureHandle(ql.FlatForward(valuation_date, 0.0, inflation_day_counter))
    )
    helpers.append(helper)

# Build the inflation curve using the new constructor (QuantLib >=1.34)
inflation_ts = ql.PiecewiseZeroInflation(
    valuation_date,
    temp_index.lastFixingDate(),
    frequency,
    inflation_day_counter,
    helpers
)
inflation_ts.enableExtrapolation()

inflation_handle = ql.ZeroInflationTermStructureHandle(inflation_ts)

# Create index with curve
inflation_index = ql.ZeroInflationIndex(
    "RUCPI",
    region,
    False,  # revised
    frequency,
    observation_lag,
    ql.RUBCurrency(),
    inflation_handle
)

# ===== Корректировка денежных потоков на инфляцию =====
nominal_cashflows = bond.cashflows()
adjusted_leg = []
base_fixing = inflation_index.fixing(valuation_date, True)  # True для прогнозирования, если нужно

for cf in nominal_cashflows:
    cf_date = cf.date()
    if cf_date <= valuation_date:
        continue  # Пропускаем прошлые потоки (если есть)
    fixing = inflation_index.fixing(cf_date, True)
    adjusted_amount = cf.amount() * (base_fixing / fixing)
    adjusted_cf = ql.SimpleCashFlow(adjusted_amount, cf_date)
    adjusted_leg.append(adjusted_cf)

# ===== Создание облигации с скорректированными потоками =====
issue_date = ql.Date()  # Не указана
adjusted_bond = ql.Bond(
    0,  # settlementDays
    calendar,
    face_value,
    maturity,
    issue_date,
    adjusted_leg
)

# ===== Расчёт доходности с поправкой на инфляцию (реальная YTM) =====
# Используем грязную цену, так как скорректированные потоки уже в реальных терминах сегодняшнего дня
dirty_bond_price = ql.BondPrice(price / face_value * 100, ql.BondPrice.Dirty)
adjusted_ytm = adjusted_bond.bondYield(
    dirty_bond_price,
    day_counter,
    ql.Compounded,
    ql.Monthly
)

# ===== Вывод результатов =====
print(f"Дата погашения: {maturity}")
print(f"Дата следующего купона: {first_coupon_date}")
print(f"Размер купона: {coupon_rate * face_value:.2f} ₽")
print(f"НКД: {accrued_interest_value:.2f} ₽")
print(f"Чистая цена: {clean_price:.2f} ₽")
print(f"Грязная цена: {price:.2f} ₽")
print(f"Номинальная доходность к погашению (YTM): {ytm * 100:.2f}% годовых")
print(f"Реальная доходность к погашению (с поправкой на инфляцию): {adjusted_ytm * 100:.2f}% годовых")