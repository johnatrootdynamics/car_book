import ExpoModulesCore
import PayPal

struct CheckoutOptions: Record {
  @Field var clientId: String = ""
  @Field var merchantId: String = ""
  @Field var sandbox: Bool = false
  @Field var orderId: String = ""
  @Field var returnUrl: String = ""
  @Field var cancelUrl: String = ""
  @Field var fallbackUrl: String = ""
  @Field var email: String?
}

public final class TrackOpsPayPalModule: Module {
  private var checkout: PayPalClient?
  private var result: Promise?

  public func definition() -> ModuleDefinition {
    Name("TrackOpsPayPal")

    AsyncFunction("start") { (options: CheckoutOptions, promise: Promise) in
      guard self.checkout == nil,
            let returnURL = URL(string: options.returnUrl), let cancelURL = URL(string: options.cancelUrl),
            let fallbackURL = URL(string: options.fallbackUrl) else {
        promise.resolve(["status": "unavailable"])
        return
      }
      let config = CoreConfig(
        clientID: options.clientId, environment: options.sandbox ? .sandbox : .live,
        merchantID: options.merchantId
      )
      let client = PayPalClient(config: config)
      self.checkout = client
      self.result = promise
      client.createPayPalSession(
        sessionType: .checkout,
        userIdentity: options.email.map { PayPalUserIdentity(email: $0, phone: nil) },
        urlConfig: PayPalURLConfig(
          returnAppURL: returnURL, cancelAppURL: cancelURL, fallbackSchemeURL: fallbackURL
        ),
        userAction: .payNow
      )
      client.start(orderID: options.orderId) { [weak self, weak client] response in
        guard let self, let client, self.checkout === client else { return }
        switch response {
        case .success(let approved):
          self.finish(["status": "approved", "orderId": approved.orderID])
        case .failure(let error) where PayPalError.isCheckoutCanceled(error):
          self.finish(["status": "canceled"])
        case .failure:
          self.finish(["status": "unavailable"])
        }
      }
    }.runOnQueue(.main)

    AsyncFunction("handleReturn") { (link: String) -> Bool in
      guard let client = self.checkout, let url = URL(string: link) else { return false }
      client.handleReturnURL(url)
      return true
    }.runOnQueue(.main)

    AsyncFunction("leave") {
      self.finish(["status": "pending"])
    }.runOnQueue(.main)
  }

  private func finish(_ value: [String: String]) {
    let promise = result
    checkout = nil
    result = nil
    promise?.resolve(value)
  }
}
