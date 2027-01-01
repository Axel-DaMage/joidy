package com.joidy.app.data

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Keystore-backed token store. An AES-256/GCM key lives in AndroidKeyStore
 * (hardware-backed on devices that support it) and only ciphertexts rest in
 * SharedPreferences — functionally what EncryptedSharedPreferences did, minus
 * the deprecated `security-crypto` dependency.
 *
 * Tokens are stored per server profile so switching profiles keeps each
 * server's session intact.
 */
class TokenStore(context: Context) {

    private val prefs = context.getSharedPreferences("joidy_tokens", Context.MODE_PRIVATE)
    private val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }

    data class Tokens(val accessToken: String, val refreshToken: String)

    fun save(profileId: String, accessToken: String, refreshToken: String) {
        prefs.edit()
            .putString(key(profileId, "access"), encrypt(accessToken))
            .putString(key(profileId, "refresh"), encrypt(refreshToken))
            .apply()
    }

    fun tokens(profileId: String): Tokens? {
        val access = prefs.getString(key(profileId, "access"), null)?.let { decrypt(it) }
        val refresh = prefs.getString(key(profileId, "refresh"), null)?.let { decrypt(it) }
        return if (access != null && refresh != null) Tokens(access, refresh) else null
    }

    fun clear(profileId: String) {
        prefs.edit()
            .remove(key(profileId, "access"))
            .remove(key(profileId, "refresh"))
            .apply()
    }

    private fun key(profileId: String, which: String) = "tok_${profileId}_$which"

    private fun getOrCreateKey(): SecretKey {
        (keyStore.getEntry(ALIAS, null) as? KeyStore.SecretKeyEntry)?.let { return it.secretKey }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        generator.init(
            KeyGenParameterSpec.Builder(
                ALIAS,
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
            )
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build(),
        )
        return generator.generateKey()
    }

    private fun encrypt(plain: String): String {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKey())
        val ciphertext = cipher.doFinal(plain.toByteArray(Charsets.UTF_8))
        val iv = Base64.encodeToString(cipher.iv, Base64.NO_WRAP)
        val ct = Base64.encodeToString(ciphertext, Base64.NO_WRAP)
        return "$iv:$ct"
    }

    private fun decrypt(blob: String): String? {
        val parts = blob.split(":")
        if (parts.size != 2) return null
        return try {
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(
                Cipher.DECRYPT_MODE,
                getOrCreateKey(),
                GCMParameterSpec(128, Base64.decode(parts[0], Base64.NO_WRAP)),
            )
            String(cipher.doFinal(Base64.decode(parts[1], Base64.NO_WRAP)), Charsets.UTF_8)
        } catch (e: Exception) {
            null
        }
    }

    private companion object {
        const val ALIAS = "joidy.token_key"
    }
}
