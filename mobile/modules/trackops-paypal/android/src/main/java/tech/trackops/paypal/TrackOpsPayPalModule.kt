package tech.trackops.paypal

import android.content.Intent
import android.net.Uri
import com.paypal.android.corepayments.CoreConfig
import com.paypal.android.corepayments.CoreEnvironment
import com.paypal.android.corepayments.model.TokenType
import com.paypal.android.paypalpayments.PayPalClient
import com.paypal.android.paypalpayments.PayPalFinishStartResult
import com.paypal.android.paypalpayments.PayPalPresentAuthChallengeResult
import com.paypal.android.paypalpayments.PayPalUserAction
import com.paypal.android.paypalpayments.PayPalUserIdentity
import com.paypal.android.paypalpayments.ReturnToAppUrlConfig
import expo.modules.kotlin.Promise
import expo.modules.kotlin.modules.Module
import expo.modules.kotlin.modules.ModuleDefinition
import expo.modules.kotlin.records.Field
import expo.modules.kotlin.records.Record

class CheckoutOptions : Record {
  @Field val clientId: String = ""
  @Field val merchantId: String = ""
  @Field val sandbox: Boolean = false
  @Field val orderId: String = ""
  @Field val returnUrl: String = ""
  @Field val cancelUrl: String = ""
  @Field val fallbackUrl: String = ""
  @Field val email: String? = null
}

class TrackOpsPayPalModule : Module() {
  private var checkout: PayPalClient? = null
  private var result: Promise? = null

  override fun definition() = ModuleDefinition {
    Name("TrackOpsPayPal")

    AsyncFunction("start") { options: CheckoutOptions, promise: Promise ->
      val activity = appContext.currentActivity
      if (activity == null || checkout != null) {
        promise.resolve(mapOf("status" to "unavailable"))
        return@AsyncFunction
      }
      val config = CoreConfig(
        options.clientId,
        options.merchantId,
        if (options.sandbox) CoreEnvironment.SANDBOX else CoreEnvironment.LIVE
      )
      val client = PayPalClient(activity, config)
      checkout = client
      result = promise
      client.createPayPalSession(
        TokenType.ORDER_ID,
        options.email?.let { PayPalUserIdentity(email = it) },
        ReturnToAppUrlConfig(options.returnUrl, options.cancelUrl, options.fallbackUrl),
        PayPalUserAction.PAY_NOW
      )
      client.start(activity, options.orderId) { started ->
        if (checkout === client && started is PayPalPresentAuthChallengeResult.Failure) {
          finish("unavailable")
        }
      }
    }.runOnQueue(expo.modules.kotlin.functions.Queues.MAIN)

    AsyncFunction("handleReturn") { link: String ->
      val client = checkout ?: return@AsyncFunction false
      when (val returned = client.finishStart(Intent(Intent.ACTION_VIEW, Uri.parse(link)))) {
        is PayPalFinishStartResult.Success -> finish("approved", returned.orderId)
        is PayPalFinishStartResult.Canceled -> finish("canceled")
        is PayPalFinishStartResult.Failure -> finish("unavailable")
        else -> return@AsyncFunction false
      }
      true
    }.runOnQueue(expo.modules.kotlin.functions.Queues.MAIN)

    AsyncFunction("leave") {
      finish("pending")
    }.runOnQueue(expo.modules.kotlin.functions.Queues.MAIN)
  }

  private fun finish(status: String, orderId: String? = null) {
    val promise = result
    checkout = null
    result = null
    promise?.resolve(mapOf("status" to status, "orderId" to orderId))
  }
}
