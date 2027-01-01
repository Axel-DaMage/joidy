package com.joidy.app.net

import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST

/** Unauthenticated auth endpoints (api/routers/auth.py). Runs on its own
 *  OkHttp client without the 401 authenticator so token refresh can never
 *  recurse into itself. */
interface AuthApi {

    @POST("auth/login")
    suspend fun login(@Body body: LoginRequest): TokenResponse

    /** Exchange a refresh token for a rotated pair (single-use, #1457). */
    @POST("auth/refresh")
    suspend fun refresh(@Body body: RefreshRequest): TokenResponse

    @POST("auth/logout")
    suspend fun logout(@Body body: LogoutRequest): StatusResponse

    @GET("auth/status")
    suspend fun status(): AuthStatus

    /** Device pairing redeem — backend lands in #2741 (in flight). */
    @POST("auth/pair/redeem")
    suspend fun redeemPairing(@Body body: PairRedeemRequest): TokenResponse
}
