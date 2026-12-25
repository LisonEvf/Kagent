from .macClient import MacClient, MacStandardClient, MacExtendedClient

macQuotationClient = MacStandardClient
macExQuotationClient = MacExtendedClient

__all__ = [
    'MacClient', 'MacStandardClient', 'MacExtendedClient',
    'macQuotationClient', 'macExQuotationClient',
]
