from .contracts import Company

BENCHMARK = "^NSEI"
COMPANIES = {
    company.symbol: company
    for company in (
        Company(symbol="RELIANCE", name="Reliance Industries", sector="Energy", bse_code="500325"),
        Company(symbol="TCS", name="Tata Consultancy Services", sector="Information Technology", bse_code="532540"),
        Company(symbol="INFY", name="Infosys", sector="Information Technology", bse_code="500209"),
        Company(symbol="HDFCBANK", name="HDFC Bank", sector="Financials", bse_code="500180"),
        Company(symbol="ICICIBANK", name="ICICI Bank", sector="Financials", bse_code="532174"),
        Company(symbol="BHARTIARTL", name="Bharti Airtel", sector="Telecommunications", bse_code="532454"),
    )
}
