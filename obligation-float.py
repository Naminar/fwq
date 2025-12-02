import QuantLib as ql

# ===== Исходные параметры =====
valuation_date = ql.Date(14, 11, 2025)  # сегодняшняя дата
maturity = ql.Date(17, 9, 2030)
face_value = 1000
price = 1002.5  # текущая рыночная цена (грязная)
accrued_interest_value = 5.5
clean_price = price - accrued_interest_value
spread = 0.00  # Добавка к ставке (например, 0.01 для +1%)

# ===== Данные по ставкам/инфляции (Прогноз) =====
# Используем эти данные и как прогноз ставки (для расчета купонов),
# и как инфляцию (для расчета реальной доходности)
input_dates = [
    ql.Date(15, 11, 2025), ql.Date(15, 11, 2026), ql.Date(15, 11, 2027),
    ql.Date(15, 11, 2028), ql.Date(15, 11, 2029), ql.Date(15, 11, 2030)
]
input_rates = [0.08, 0.08, 0.07, 0.06, 0.05, 0.05]

# ===== Настройки QuantLib =====
ql.Settings.instance().evaluationDate = valuation_date
calendar = ql.Russia()
day_counter = ql.ActualActual(ql.ActualActual.Bond)
curve_day_counter = ql.Actual365Fixed()

# ==============================================================================
# ЧАСТЬ 1: НОМИНАЛЬНАЯ YTM (Без учета инфляции)
# ==============================================================================

# 1. Создаем кривую ставок для прогноза купонов
yield_curve = ql.ZeroCurve(
    input_dates,
    input_rates,
    curve_day_counter,
    calendar,
    ql.Linear(),
    ql.Compounded,
    ql.Annual
)
yield_curve.enableExtrapolation()
term_structure_handle = ql.YieldTermStructureHandle(yield_curve)

# 2. Создаем индекс (прокси ставки)
index = ql.IborIndex(
    "ForecastIndex",
    ql.Period(ql.Quarterly),
    0,
    ql.RUBCurrency(),
    calendar,
    ql.ModifiedFollowing,
    False,
    curve_day_counter,
    term_structure_handle
)
index.addFixing(valuation_date, input_rates[0])

# 3. Расписание
first_coupon_date = ql.Date(23, 12, 2025)
schedule = ql.Schedule(
    first_coupon_date, maturity, ql.Period(ql.Quarterly),
    calendar, ql.ModifiedFollowing, ql.ModifiedFollowing,
    ql.DateGeneration.Backward, False
)

# 4. Создаем Облигацию (Floater) - Исправленный вызов конструктора
# Передаем аргументы позиционно, чтобы избежать ошибки с ключевыми словами
bond = ql.FloatingRateBond(
    0,                     # settlementDays
    face_value,            # faceAmount
    schedule,              # schedule
    index,                 # index
    day_counter,           # accrualDayCounter (позиция 5)
    ql.ModifiedFollowing,  # paymentConvention
    0,                     # fixingDays
    [1.0],                 # gearings
    [spread]               # spreads
)

# 5. Привязываем движок для расчета будущих купонов
bond.setPricingEngine(ql.DiscountingBondEngine(term_structure_handle))

# 6. Считаем Номинальную YTM
bond_price_clean_ql = ql.BondPrice(clean_price / face_value * 100, ql.BondPrice.Clean)
nominal_ytm = bond.bondYield(
    bond_price_clean_ql,
    day_counter,
    ql.Compounded,
    ql.Monthly
)

# ==============================================================================
# ЧАСТЬ 2: РЕАЛЬНАЯ YTM (С поправкой на инфляцию)
# ==============================================================================

# 1. Настройка инфляционной кривой
observation_lag = ql.Period(1, ql.Months)
frequency = ql.Monthly
inflation_day_counter = ql.Actual365Fixed()
cpi_interpolation = ql.CPI.Flat
bdc = ql.ModifiedFollowing

region = ql.CustomRegion("Russia", "RU")
temp_inflation_index = ql.ZeroInflationIndex(
    "RUCPI", region, False, frequency, observation_lag, ql.RUBCurrency()
)
# Базовая фиксация (за месяц до оценки)
base_cpi_date = valuation_date - observation_lag
temp_inflation_index.addFixing(base_cpi_date, 100.0)

# Хелперы для построения кривой
helpers = []
for d, r in zip(input_dates, input_rates):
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

# Построение кривой
inflation_ts = ql.PiecewiseZeroInflation(
    valuation_date,
    temp_inflation_index.lastFixingDate(),
    frequency,
    inflation_day_counter,
    helpers
)
inflation_ts.enableExtrapolation()
inflation_handle = ql.ZeroInflationTermStructureHandle(inflation_ts)

# Индекс с кривой
inflation_index = ql.ZeroInflationIndex(
    "RUCPI", region, False, frequency, observation_lag, ql.RUBCurrency(), inflation_handle
)

# 2. Корректировка денежных потоков
nominal_cashflows = bond.cashflows()
adjusted_leg = []
base_fixing = inflation_index.fixing(valuation_date, True)

for cf in nominal_cashflows:
    cf_date = cf.date()
    if cf_date <= valuation_date:
        continue
    
    # Берем номинальный поток (рассчитанный в части 1)
    nominal_amount = cf.amount()
    
    # Считаем дефлятор: CPI_base / CPI_future
    # Если инфляция положительная, fixing > base_fixing, дефлятор < 1
    fixing = inflation_index.fixing(cf_date, True)
    deflator = base_fixing / fixing
    
    adjusted_amount = nominal_amount * deflator
    adjusted_cf = ql.SimpleCashFlow(adjusted_amount, cf_date)
    adjusted_leg.append(adjusted_cf)

# 3. Создаем "Реальную" Облигацию из скорректированных потоков
# Используем settlementDays=0, calendar, faceAmount, maturity, issueDate, cashflows
adjusted_bond = ql.Bond(
    0, calendar, face_value, maturity, ql.Date(), adjusted_leg
)

# 4. Считаем Реальную YTM
# Используем грязную цену, так как cashflows уже представляют собой полную реальную стоимость
bond_price_dirty_ql = ql.BondPrice(price / face_value * 100, ql.BondPrice.Dirty)
real_ytm = adjusted_bond.bondYield(
    bond_price_dirty_ql,
    day_counter,
    ql.Compounded,
    ql.Monthly
)

# ===== Вывод результатов =====
print(f"Дата погашения: {maturity}")
print(f"Дата следующего купона: {first_coupon_date}")
print(f"НКД: {accrued_interest_value:.2f} ₽")
print(f"Чистая цена: {clean_price:.2f} ₽")
print(f"Грязная цена: {price:.2f} ₽")
print("-" * 50)
print(f"Номинальная доходность (Nominal YTM): {nominal_ytm * 100:.2f}% годовых")
print(f"Реальная доходность (Real YTM):       {real_ytm * 100:.2f}% годовых")
