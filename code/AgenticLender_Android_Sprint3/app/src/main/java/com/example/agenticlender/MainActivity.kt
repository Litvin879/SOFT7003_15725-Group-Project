package com.example.agenticlender

import android.Manifest
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.result.contract.ActivityResultContracts
import android.util.Patterns
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.example.agenticlender.ui.theme.AgenticLenderTheme
import com.google.firebase.auth.FirebaseAuth
import com.google.firebase.auth.FirebaseUser
import com.google.firebase.firestore.FirebaseFirestore
import com.google.firebase.firestore.FieldValue
import com.google.firebase.firestore.Source
import com.google.firebase.firestore.DocumentSnapshot
import java.util.Locale
import java.text.NumberFormat

// Keeps the form values together while the borrower moves between screens.
data class MortgageApplication(
    val annualIncome: Double = 0.0,
    val monthlyDebtRepayments: Double = 0.0,
    val depositAmount: Double = 0.0,
    val mortgageTerm: Int = 0,
    val firstTimeBuyer: Boolean = false,
    val askingPrice: Double = 0.0,
    val town: String = "",
    val county: String = "",
    val propertySize: Double = 0.0,
    val bedrooms: Int = 0,
    val propertyType: String = "",
    val berRating: String = ""
)

class MainActivity : ComponentActivity() {
    private val requestNotifications = registerForActivityResult(ActivityResultContracts.RequestPermission()) { }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        BorrowerNotificationHelper.createChannels(this)
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestNotifications.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
        setContent {
            AgenticLenderTheme {
                AgenticLenderApp(this@MainActivity)
            }
        }
    }
}

@Composable
fun AgenticLenderApp(activity: ComponentActivity) {
    val auth = remember { FirebaseAuth.getInstance() }
    val firestore = remember { FirebaseFirestore.getInstance() }

    var userUid by remember { mutableStateOf(auth.currentUser?.uid) }
    var currentScreen by remember { mutableStateOf("home") }
    var applicationId by remember { mutableStateOf("") }
    var application by remember { mutableStateOf(MortgageApplication()) }

    var isAuthLoading by remember { mutableStateOf(false) }
    var authError by remember { mutableStateOf<String?>(null) }
    var registrationName by rememberSaveable { mutableStateOf("") }
    var isSubmitting by remember { mutableStateOf(false) }
    var submissionError by remember { mutableStateOf<String?>(null) }

    // Updates the UI when Firebase signs a user in or out.
    DisposableEffect(auth) {
        val listener = FirebaseAuth.AuthStateListener { firebaseAuth ->
            userUid = firebaseAuth.currentUser?.uid
        }
        auth.addAuthStateListener(listener)
        onDispose { auth.removeAuthStateListener(listener) }
    }

    if (userUid == null || isAuthLoading) {
        AuthScreen(
            isLoading = isAuthLoading,
            errorMessage = authError,
            onAuthenticate = { email, password, createAccount, name ->
                if (!isAuthLoading) {
                    authError = null
                    isAuthLoading = true
                    registrationName = if (createAccount) name else ""

                    val task = if (createAccount) {
                        auth.createUserWithEmailAndPassword(email, password)
                    } else {
                        auth.signInWithEmailAndPassword(email, password)
                    }

                    task.addOnCompleteListener { result ->
                        isAuthLoading = false
                        if (result.isSuccessful) {
                            authError = null
                            // The auth state listener opens the profile gate before allowing access.
                        } else {
                            authError = result.exception?.localizedMessage
                                ?: "Authentication failed. Check your details and try again."
                        }
                    }
                }
            }
        )
        return
    }

    val signedInUid = userUid ?: return

    fun signOut() {
        auth.signOut()
        currentScreen = "home"
        registrationName = ""
        applicationId = ""
        application = MortgageApplication()
        submissionError = null
        authError = null
    }

    val activeUser = auth.currentUser ?: return
    key(signedInUid) {
        BorrowerProfileGate(activeUser, registrationName, onSignOut = { signOut() }) { profileName ->
            BorrowerNotificationWatcher(activity, signedInUid)
            when (currentScreen) {
                "home" -> BorrowerHomeScreen(
                    uid = signedInUid,
                    name = profileName,
                    onNewApplication = {
                        application = MortgageApplication()
                        applicationId = ""
                        currentScreen = "financial"
                    },
                    onOpenApplication = { id ->
                        applicationId = id
                        currentScreen = "status"
                    },
                    onSignOut = { signOut() }
                )
                "financial" -> FinancialDetailsScreen(
                    signedInEmail = auth.currentUser?.email ?: "",
                    onSignOut = { signOut() },
                    onContinue = { income, monthlyDebt, deposit, term, firstBuyer ->
                        application = application.copy(
                            annualIncome = income,
                            monthlyDebtRepayments = monthlyDebt,
                            depositAmount = deposit,
                            mortgageTerm = term,
                            firstTimeBuyer = firstBuyer
                        )
                        submissionError = null
                        currentScreen = "property"
                    }
                )

                "property" -> PropertyDetailsScreen(
                    isSubmitting = isSubmitting,
                    submissionError = submissionError,
                    onSubmit = { town, county, size, rooms, type, ber, price ->
                        if (!isSubmitting) {
                            // Ensure the same user is still signed in when submitting.
                            val activeUser = auth.currentUser
                            if (activeUser == null || activeUser.uid != signedInUid) {
                                submissionError = "Please sign in again before submitting."
                            } else {
                                isSubmitting = true
                                submissionError = null

                                val completedApplication = application.copy(
                                    town = town,
                                    county = county,
                                    propertySize = size,
                                    bedrooms = rooms,
                                    propertyType = type,
                                    berRating = ber,
                                    askingPrice = price
                                )
                                application = completedApplication

                                // Use Sam's exact Firestore collection and field names.
                                val applicationData = hashMapOf<String, Any?>(
                                    "borrowerID" to activeUser.uid,
                                    "brokerID" to null,
                                    "createdAt" to FieldValue.serverTimestamp(),
                                    "status" to "Applied",
                                    "propertyDetails" to hashMapOf<String, Any>(
                                        "askingPrice" to completedApplication.askingPrice,
                                        "town" to completedApplication.town,
                                        "county" to completedApplication.county,
                                        "bedrooms" to completedApplication.bedrooms,
                                        "propertyType" to completedApplication.propertyType,
                                        "berRating" to completedApplication.berRating,
                                        "floorAreaSqm" to completedApplication.propertySize
                                    ),
                                    "financialDetails" to hashMapOf<String, Any>(
                                        "annualIncome" to completedApplication.annualIncome,
                                        "monthlyDebtRepayments" to completedApplication.monthlyDebtRepayments,
                                        "depositEuro" to completedApplication.depositAmount,
                                        "mortgageTermYears" to completedApplication.mortgageTerm,
                                        "firstTimeBuyer" to completedApplication.firstTimeBuyer
                                    )
                                )

                                // add() creates the document with an automatic Firestore ID.
                                firestore.collection("application").add(applicationData)
                                    .addOnSuccessListener { savedDocument ->
                                        applicationId = savedDocument.id
                                        isSubmitting = false
                                        currentScreen = "status"
                                    }
                                    .addOnFailureListener { error ->
                                        isSubmitting = false
                                        submissionError = "Could not save application: " +
                                                (error.localizedMessage ?: "Check your Firebase access.")
                                    }
                            }
                        }
                    }
                )

                "status" -> ApplicationStatusScreen(
                    applicationId = applicationId,
                    borrowerName = profileName,
                    onHome = { currentScreen = "home" },
                    onNewApplication = {
                        application = MortgageApplication()
                        applicationId = ""
                        currentScreen = "financial"
                    },
                    onSignOut = { signOut() }
                )
            }
        }
    }
}

@Composable
fun AuthScreen(
    isLoading: Boolean,
    errorMessage: String?,
    onAuthenticate: (String, String, Boolean, String) -> Unit
) {
    var name by rememberSaveable { mutableStateOf("") }
    var email by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var createAccount by remember { mutableStateOf(false) }
    var localError by remember { mutableStateOf<String?>(null) }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(24.dp),
        horizontalAlignment = Alignment.CenterHorizontally
    ) {
        Spacer(modifier = Modifier.height(36.dp))
        Text("Agentic Lender", fontSize = 28.sp)
        Spacer(modifier = Modifier.height(8.dp))
        Text(if (createAccount) "Create Borrower Account" else "Borrower Sign In", fontSize = 20.sp)
        Spacer(modifier = Modifier.height(28.dp))

        if (createAccount) {
            OutlinedTextField(
                value = name,
                onValueChange = { name = it },
                label = { Text("Full Name") },
                singleLine = true,
                enabled = !isLoading,
                modifier = Modifier.fillMaxWidth()
            )
            Spacer(modifier = Modifier.height(12.dp))
        }
        OutlinedTextField(
            value = email,
            onValueChange = { email = it },
            label = { Text("Email Address") },
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email),
            singleLine = true,
            modifier = Modifier.fillMaxWidth()
        )
        Spacer(modifier = Modifier.height(12.dp))
        OutlinedTextField(
            value = password,
            onValueChange = { password = it },
            label = { Text("Password") },
            visualTransformation = PasswordVisualTransformation(),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
            singleLine = true,
            modifier = Modifier.fillMaxWidth()
        )

        val displayedError = localError ?: errorMessage
        if (displayedError != null) {
            Spacer(modifier = Modifier.height(12.dp))
            Text(displayedError, color = MaterialTheme.colorScheme.error)
        }

        Spacer(modifier = Modifier.height(24.dp))
        Button(
            onClick = {
                val cleanEmail = email.trim()
                if (createAccount && name.isBlank()) {
                    localError = "Enter your full name."
                } else if (!Patterns.EMAIL_ADDRESS.matcher(cleanEmail).matches() || password.length < 6) {
                    localError = "Enter a valid email and password (at least 6 characters)."
                } else {
                    localError = null
                    onAuthenticate(cleanEmail, password, createAccount, name.trim())
                }
            },
            enabled = !isLoading,
            modifier = Modifier.fillMaxWidth()
        ) {
            Text(if (isLoading) "Please wait..." else if (createAccount) "Create Account" else "Sign In")
        }
        Spacer(modifier = Modifier.height(12.dp))
        TextButton(
            onClick = {
                createAccount = !createAccount
                localError = null
            },
            enabled = !isLoading
        ) {
            Text(if (createAccount) "Already have an account? Sign In" else "No account? Create One")
        }
    }
}


@Composable
fun FinancialDetailsScreen(
    signedInEmail: String,
    onSignOut: () -> Unit,
    onContinue: (Double, Double, Double, Int, Boolean) -> Unit
) {
    var annualIncome by remember { mutableStateOf("") }
    var monthlyDebt by remember { mutableStateOf("") }
    var depositAmount by remember { mutableStateOf("") }
    var mortgageTerm by remember { mutableStateOf("") }
    var firstTimeBuyer by remember { mutableStateOf<Boolean?>(null) }

    // Show exactly which input needs correcting
    var errorMessage by remember { mutableStateOf("") }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(24.dp),
        horizontalAlignment = Alignment.CenterHorizontally
    ) {
        Text("Agentic Lender", fontSize = 28.sp)
        Spacer(modifier = Modifier.height(8.dp))
        Text("Borrower Financial Details", fontSize = 20.sp)

        if (signedInEmail.isNotBlank()) {
            Spacer(modifier = Modifier.height(8.dp))
            Text("Signed in: $signedInEmail", fontSize = 12.sp)
        }

        TextButton(onClick = onSignOut) {
            Text("Sign Out")
        }

        Spacer(modifier = Modifier.height(22.dp))

        OutlinedTextField(
            value = annualIncome,
            onValueChange = {
                annualIncome = it
                errorMessage = ""
            },
            label = { Text("Annual Gross Income (€)") },
            keyboardOptions = KeyboardOptions(
                keyboardType = KeyboardType.Decimal
            ),
            singleLine = true,
            modifier = Modifier.fillMaxWidth()
        )

        Spacer(modifier = Modifier.height(12.dp))

        OutlinedTextField(
            value = monthlyDebt,
            onValueChange = {
                monthlyDebt = it
                errorMessage = ""
            },
            label = { Text("Monthly Debt Repayments (€)") },
            keyboardOptions = KeyboardOptions(
                keyboardType = KeyboardType.Decimal
            ),
            singleLine = true,
            modifier = Modifier.fillMaxWidth()
        )

        Spacer(modifier = Modifier.height(12.dp))

        OutlinedTextField(
            value = depositAmount,
            onValueChange = {
                depositAmount = it
                errorMessage = ""
            },
            label = { Text("Deposit Amount (€)") },
            keyboardOptions = KeyboardOptions(
                keyboardType = KeyboardType.Decimal
            ),
            singleLine = true,
            modifier = Modifier.fillMaxWidth()
        )

        Spacer(modifier = Modifier.height(12.dp))

        OutlinedTextField(
            value = mortgageTerm,
            onValueChange = {
                mortgageTerm = it
                errorMessage = ""
            },
            label = { Text("Mortgage Term (Years)") },
            keyboardOptions = KeyboardOptions(
                keyboardType = KeyboardType.Number
            ),
            singleLine = true,
            modifier = Modifier.fillMaxWidth()
        )

        Spacer(modifier = Modifier.height(12.dp))
        Text("Are you a first-time buyer?")
        Row(verticalAlignment = Alignment.CenterVertically) {
            RadioButton(selected = firstTimeBuyer == true, onClick = { firstTimeBuyer = true; errorMessage = "" })
            Text("Yes")
            RadioButton(selected = firstTimeBuyer == false, onClick = { firstTimeBuyer = false; errorMessage = "" })
            Text("No")
        }
        if (errorMessage.isNotEmpty()) {
            Spacer(modifier = Modifier.height(8.dp))
            Text(
                errorMessage,
                color = MaterialTheme.colorScheme.error
            )
        }

        Spacer(modifier = Modifier.height(24.dp))

        Button(
            onClick = {
                // Remove extra spaces before converting
                val income = annualIncome.trim().replace(",", ".").toDoubleOrNull()
                val debt = monthlyDebt.trim().replace(",", ".").toDoubleOrNull()
                val deposit = depositAmount.trim().replace(",", ".").toDoubleOrNull()
                val term = mortgageTerm.trim().toIntOrNull()

                // Identify the specific invalid field
                errorMessage = when {
                    income == null || !income.isFinite() || income <= 0 ->
                        "Enter a valid annual income."

                    debt == null || !debt.isFinite() || debt < 0 ->
                        "Enter valid monthly debt repayments (0 is allowed)."

                    deposit == null || !deposit.isFinite() || deposit < 0 ->
                        "Enter a valid deposit amount."

                    term == null || term <= 0 ->
                        "Enter a valid mortgage term in whole years."

                    firstTimeBuyer == null -> "Select whether you are a first-time buyer."

                    else -> ""
                }

                // Continue only when every value is valid
                if (errorMessage.isEmpty()) {
                    onContinue(
                        income!!,
                        debt!!,
                        deposit!!,
                        term!!,
                        firstTimeBuyer!!
                    )
                }
            },
            modifier = Modifier.fillMaxWidth()
        ) {
            Text("Continue")
        }
    }
}

@Composable
fun PropertyDetailsScreen(
    isSubmitting: Boolean,
    submissionError: String?,
    onSubmit: (String, String, Double, Int, String, String, Double) -> Unit
) {
    var town by remember { mutableStateOf("") }
    var county by remember { mutableStateOf("") }
    var propertySize by remember { mutableStateOf("") }
    var bedrooms by remember { mutableStateOf("") }
    var propertyType by remember { mutableStateOf("") }
    var berRating by remember { mutableStateOf("") }
    var askingPrice by remember { mutableStateOf("") }
    var validationError by remember { mutableStateOf("") }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(24.dp),
        horizontalAlignment = Alignment.CenterHorizontally
    ) {
        Text("Agentic Lender", fontSize = 28.sp)
        Spacer(modifier = Modifier.height(8.dp))
        Text("Property Details", fontSize = 20.sp)
        Spacer(modifier = Modifier.height(30.dp))

        OutlinedTextField(
            value = town,
            onValueChange = { town = it },
            label = { Text("Town (e.g. Killarney)") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth()
        )
        Spacer(modifier = Modifier.height(12.dp))
        OutlinedTextField(
            value = county,
            onValueChange = { county = it },
            label = { Text("County (e.g. Kerry)") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth()
        )
        Spacer(modifier = Modifier.height(12.dp))
        OutlinedTextField(
            value = propertySize,
            onValueChange = { propertySize = it },
            label = { Text("Floor Area (m²)") },
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
            singleLine = true,
            modifier = Modifier.fillMaxWidth()
        )
        Spacer(modifier = Modifier.height(12.dp))
        OutlinedTextField(
            value = bedrooms,
            onValueChange = { bedrooms = it },
            label = { Text("Bedrooms") },
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
            singleLine = true,
            modifier = Modifier.fillMaxWidth()
        )
        Spacer(modifier = Modifier.height(12.dp))
        val propertyTypes = linkedMapOf(
            "Detached house" to "detached_house",
            "Semi-detached house" to "semi_detached_house",
            "Terraced house" to "terraced_house",
            "Apartment" to "apartment",
            "Bungalow" to "bungalow"
        )
        var propertyMenuExpanded by remember { mutableStateOf(false) }

        Box(modifier = Modifier.fillMaxWidth()) {
            OutlinedButton(
                onClick = { propertyMenuExpanded = true },
                enabled = !isSubmitting,
                modifier = Modifier.fillMaxWidth()
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(propertyTypes.entries.firstOrNull {
                        it.value == propertyType
                    }?.key ?: "Select Property Type")
                    Text("▾")
                }
            }
            DropdownMenu(
                expanded = propertyMenuExpanded,
                onDismissRequest = { propertyMenuExpanded = false }
            ) {
                propertyTypes.forEach { (label, value) ->
                    DropdownMenuItem(
                        text = { Text(label) },
                        onClick = {
                            propertyType = value
                            propertyMenuExpanded = false
                            validationError = ""
                        }
                    )
                }
            }
        }
        Spacer(modifier = Modifier.height(12.dp))
        OutlinedTextField(
            value = berRating,
            onValueChange = { berRating = it },
            label = { Text("BER Rating (e.g. B2)") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth()
        )

        Spacer(modifier = Modifier.height(12.dp))
        OutlinedTextField(
            value = askingPrice,
            onValueChange = { askingPrice = it; validationError = "" },
            label = { Text("Asking Price (€)") },
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
            singleLine = true,
            modifier = Modifier.fillMaxWidth()
        )
        if (validationError.isNotEmpty()) {
            Spacer(modifier = Modifier.height(8.dp))
            Text(validationError, color = MaterialTheme.colorScheme.error)
        }
        if (submissionError != null) {
            Spacer(modifier = Modifier.height(8.dp))
            Text(submissionError, color = MaterialTheme.colorScheme.error)
        }

        Spacer(modifier = Modifier.height(24.dp))
        Button(
            onClick = {
                val size = propertySize.trim().replace(",", ".").toDoubleOrNull()
                val rooms = bedrooms.trim().toIntOrNull()
                val price = askingPrice.trim().replace(",", ".").toDoubleOrNull()
                validationError = when {
                    town.isBlank() -> "Enter the town."
                    county.isBlank() -> "Enter the county."
                    size == null || !size.isFinite() || size <= 0 -> "Enter a valid floor area."
                    rooms == null || rooms <= 0 -> "Enter a valid number of bedrooms."
                    propertyType.isBlank() -> "Select a property type."
                    berRating.isBlank() -> "Enter the BER rating."
                    price == null || !price.isFinite() || price <= 0 -> "Enter a valid asking price without thousands separators."
                    else -> ""
                }
                if (validationError.isEmpty()) {
                    onSubmit(town.trim(), county.trim(), size!!, rooms!!,
                        propertyType.trim(), berRating.trim(), price!!)
                }
            },
            enabled = !isSubmitting,
            modifier = Modifier.fillMaxWidth()
        ) {
            Text(if (isSubmitting) "Saving to Firebase..." else "Submit Application")
        }
    }
}

@Composable
fun ApplicationStatusScreen(
    applicationId: String,
    borrowerName: String,
    onHome: () -> Unit,
    onNewApplication: () -> Unit,
    onSignOut: () -> Unit
) {
    var currentStatus by remember(applicationId) { mutableStateOf("Loading...") }
    var needsInfo by remember(applicationId) { mutableStateOf(false) }
    var decisions by remember(applicationId) { mutableStateOf<List<Map<*, *>>>(emptyList()) }
    var estimatedValue by remember(applicationId) { mutableStateOf<Double?>(null) }
    var propertyLocation by remember(applicationId) { mutableStateOf("") }
    var askingPrice by remember(applicationId) { mutableStateOf<Double?>(null) }
    var showSupportReference by remember(applicationId) { mutableStateOf(false) }
    var loadError by remember(applicationId) { mutableStateOf<String?>(null) }

    // Read this specific document and listen for later AI/underwriter updates.
    DisposableEffect(applicationId) {
        val listener = FirebaseFirestore.getInstance()
            .collection("application")
            .document(applicationId)
            .addSnapshotListener { snapshot, error ->
                if (error != null) {
                    loadError = "Could not refresh your application. Please check your connection and try again."
                } else if (snapshot != null && snapshot.exists()) {
                    currentStatus = snapshot.getString("status") ?: "Unknown"
                    needsInfo = snapshot.getString("brokerReview.state") == "needs_info"
                    val rawDecisions = snapshot.get("decisions")
                    decisions = when (rawDecisions) {
                        is Map<*, *> -> rawDecisions.values.filterIsInstance<Map<*, *>>()
                        is List<*> -> rawDecisions.filterIsInstance<Map<*, *>>()
                        else -> emptyList()
                    }

                    // Keep the borrower-facing view separate from internal assessment data.
                    val valuation = snapshot.get("valuation") as? Map<*, *>
                    estimatedValue = (valuation?.get("estimated_value_eur") as? Number)?.toDouble()
                        ?.takeIf { it.isFinite() && it > 0 }
                    propertyLocation = listOfNotNull(
                        snapshot.getString("propertyDetails.town")?.takeIf { it.isNotBlank() },
                        snapshot.getString("propertyDetails.county")?.takeIf { it.isNotBlank() }
                    ).joinToString(", ")
                    askingPrice = (snapshot.get("propertyDetails.askingPrice") as? Number)?.toDouble()
                        ?.takeIf { it.isFinite() && it > 0 }
                    loadError = null
                } else {
                    loadError = "We could not find this application."
                }
            }

        onDispose { listener.remove() }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(24.dp),
        horizontalAlignment = Alignment.CenterHorizontally
    ) {
        Text("Agentic Lender", fontSize = 28.sp)
        Spacer(modifier = Modifier.height(8.dp))
        Text("Application Status", fontSize = 20.sp)
        Spacer(modifier = Modifier.height(24.dp))

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(Modifier.padding(20.dp)) {
                Text(customerStatus(currentStatus), fontSize = 23.sp)
                Spacer(Modifier.height(8.dp))
                Text(when {
                    currentStatus == "Loading..." -> "Loading your application details."
                    needsInfo && currentStatus != "Closed" -> "Please check your broker messages for the information requested."
                    currentStatus == "Applied" -> "Your application has been received. Check this page for updates from your broker and banks."
                    currentStatus == "Closed" -> "This application is closed."
                    else -> "Check your messages and bank responses for the latest information."
                })
                if (propertyLocation.isNotBlank()) {
                    Spacer(Modifier.height(12.dp))
                    Text("Property: $propertyLocation")
                }
                askingPrice?.let { Text("Asking price: ${formatEuro(it)}") }
            }
        }
        // Show an estimate only when the AI has supplied a usable value.
        estimatedValue?.let { value ->
            Spacer(Modifier.height(16.dp))
            Card(modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(16.dp)) {
                    Text("Estimated property value")
                    Text(formatEuro(value), fontSize = 23.sp)
                    Text("This is an estimate, not a mortgage approval.", fontSize = 12.sp)
                }
            }
        }
        Spacer(modifier = Modifier.height(16.dp))
        if (needsInfo && currentStatus != "Closed") {
            Text("Your broker needs more information", color = MaterialTheme.colorScheme.error)
            Spacer(modifier = Modifier.height(8.dp))
        }
        BrokerMessagesScreen(applicationId = applicationId, borrowerName = borrowerName)
        Spacer(modifier = Modifier.height(16.dp))
        Text("Bank Decisions", fontSize = 20.sp)
        if (decisions.isEmpty()) Text(when {
            loadError != null -> "Bank responses could not be refreshed."
            currentStatus == "Loading..." -> "Loading bank responses."
            currentStatus == "Closed" -> "No bank responses recorded."
            else -> "No bank has responded yet. Check here for updates."
        })
        decisions.forEach { decision ->
            val bank = decision["bankName"] as? String ?: "Bank"
            val outcome = decision["decision"] as? String ?: "Unknown"
            Card(modifier = Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
                Column(Modifier.padding(12.dp)) {
                    Text(when (outcome) {
                        "approved" -> "$bank accepted your application"
                        "declined" -> "$bank declined your application"
                        else -> "$bank: decision not yet available"
                    })
                    if (outcome == "approved") {
                        (decision["offeredLoanEuro"] as? Number)?.toDouble()?.takeIf { it.isFinite() && it > 0 }
                            ?.let { Text("Offered loan: ${formatEuro(it)}") }
                        (decision["offeredApr"] as? Number)?.toDouble()?.takeIf { it.isFinite() && it >= 0 }
                            ?.let { Text("Offered APR: ${String.format(Locale.ROOT, "%.2f", it)}%") }
                    }
                    (decision["note"] as? String)?.let { Text(it) }
                }
            }
        }

        if (loadError != null) {
            Spacer(modifier = Modifier.height(16.dp))
            Text(loadError ?: "", color = MaterialTheme.colorScheme.error)
        }

        Spacer(modifier = Modifier.height(20.dp))
        Button(onClick = onNewApplication, modifier = Modifier.fillMaxWidth()) {
            Text("Start New Application")
        }
        TextButton(onClick = onHome) { Text("My Applications") }
        TextButton(onClick = onSignOut) { Text("Sign Out") }
        TextButton(onClick = { showSupportReference = !showSupportReference }) {
            Text(if (showSupportReference) "Hide support reference" else "Show support reference")
        }
        if (showSupportReference) {
            Text("Application reference (for support)", fontSize = 12.sp)
            Text(applicationId, fontSize = 12.sp)
        }
    }
}


// A signed-in Auth account alone is not enough: verify the borrower profile on the server.
@Composable
fun BorrowerProfileGate(
    user: FirebaseUser,
    registrationName: String,
    onSignOut: () -> Unit,
    content: @Composable (String) -> Unit
) {
    val uid = user.uid
    val profile = remember(uid) { FirebaseFirestore.getInstance().collection("users").document(uid) }
    var name by rememberSaveable(uid) { mutableStateOf(registrationName) }
    var verifiedName by remember(uid) { mutableStateOf<String?>(null) }
    var busy by remember(uid) { mutableStateOf(true) }
    var missing by remember(uid) { mutableStateOf(false) }
    var error by remember(uid) { mutableStateOf<String?>(null) }
    var checkAttempt by remember(uid) { mutableStateOf(0) }

    fun verify(snapshot: DocumentSnapshot) {
        val savedName = snapshot.getString("name")
        if (snapshot.getString("role") == "Borrower" && !savedName.isNullOrBlank() &&
            snapshot.getString("email") == user.email && snapshot.getTimestamp("createdAt") != null) {
            verifiedName = savedName
            error = null
        } else {
            error = "Your existing profile is incomplete or is not a borrower profile. Contact the team."
        }
        busy = false
    }

    fun createProfile() {
        val cleanName = name.trim()
        val email = user.email
        if (cleanName.isEmpty() || email.isNullOrBlank()) {
            error = "Enter your full name and use an email account."
            busy = false
            return
        }
        busy = true
        error = null
        // Transaction avoids overwriting an existing profile, including ledger-owned fields.
        FirebaseFirestore.getInstance().runTransaction { transaction ->
            val existing = transaction.get(profile)
            if (!existing.exists()) {
                transaction.set(profile, mapOf(
                    "name" to cleanName,
                    "email" to email,
                    "role" to "Borrower",
                    "createdAt" to FieldValue.serverTimestamp()
                ))
            }
            true
        }.addOnSuccessListener {
            profile.get(Source.SERVER).addOnSuccessListener { snapshot ->
                if (snapshot.exists()) {
                    missing = false
                    verify(snapshot)
                } else {
                    busy = false
                    error = "Profile is still missing. Retry to finish registration."
                }
            }.addOnFailureListener {
                busy = false
                error = "Could not verify profile: ${it.localizedMessage}"
            }
        }.addOnFailureListener {
            busy = false
            error = "Account exists, but profile creation failed. Retry: ${it.localizedMessage}"
        }
    }

    LaunchedEffect(uid, checkAttempt) {
        busy = true
        missing = false
        error = null
        profile.get(Source.SERVER).addOnSuccessListener { snapshot ->
            if (snapshot.exists()) {
                verify(snapshot)
            } else {
                missing = true
                if (registrationName.isNotBlank() && checkAttempt == 0) createProfile()
                else busy = false
            }
        }.addOnFailureListener {
            busy = false
            error = "Could not check borrower profile: ${it.localizedMessage}"
        }
    }

    val readyName = verifiedName
    if (readyName != null) {
        content(readyName)
    } else {
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(24.dp)) {
            Text("Borrower Profile", fontSize = 24.sp)
            Spacer(Modifier.height(16.dp))
            if (busy) {
                CircularProgressIndicator()
                Text("Checking or saving your profile...")
            } else {
                if (missing) {
                    Text("Complete your borrower profile before continuing.")
                    OutlinedTextField(name, { name = it }, label = { Text("Full Name") },
                        singleLine = true, modifier = Modifier.fillMaxWidth())
                    Button(onClick = { createProfile() }, enabled = name.isNotBlank(),
                        modifier = Modifier.fillMaxWidth()) { Text("Save / Retry Profile") }
                } else {
                    Button(onClick = { checkAttempt++ }, modifier = Modifier.fillMaxWidth()) {
                        Text("Retry Profile Check")
                    }
                }
                error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
            }
            TextButton(onClick = onSignOut, enabled = !busy) { Text("Sign Out") }
        }
    }
}

@Composable
fun BorrowerHomeScreen(uid: String, name: String, onNewApplication: () -> Unit,
                       onOpenApplication: (String) -> Unit, onSignOut: () -> Unit) {
    var applications by remember(uid) { mutableStateOf<List<DocumentSnapshot>>(emptyList()) }
    var loading by remember(uid) { mutableStateOf(true) }
    var error by remember(uid) { mutableStateOf<String?>(null) }
    DisposableEffect(uid) {
        val listener = FirebaseFirestore.getInstance().collection("application")
            .whereEqualTo("borrowerID", uid).addSnapshotListener { snapshot, failure ->
                loading = false
                error = failure?.let { "Could not load your applications. Please check your connection." }
                if (failure == null) applications = snapshot?.documents.orEmpty()
            }
        onDispose { listener.remove() }
    }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(24.dp)) {
        Text("Agentic Lender", fontSize = 28.sp)
        Text("Welcome, $name")
        Spacer(Modifier.height(16.dp))
        Button(onClick = onNewApplication, modifier = Modifier.fillMaxWidth()) { Text("New Application") }
        Spacer(Modifier.height(16.dp))
        Text("My Applications", fontSize = 20.sp)
        if (loading) CircularProgressIndicator()
        else if (applications.isEmpty() && error == null) Text("No applications yet.")
        error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        applications.forEach { doc ->
            Card(modifier = Modifier.fillMaxWidth().padding(vertical = 6.dp)) {
                Column(Modifier.padding(12.dp)) {
                    Text(doc.getString("propertyDetails.town") ?: "Mortgage application")
                    val county = doc.getString("propertyDetails.county")
                    if (!county.isNullOrBlank()) Text(county)
                    val price = (doc.get("propertyDetails.askingPrice") as? Number)?.toDouble()
                    if (price != null && price.isFinite() && price > 0) Text(formatEuro(price))
                    Text(customerStatus(doc.getString("status") ?: "Unknown"))
                    TextButton(onClick = { onOpenApplication(doc.id) }) { Text("View Application") }
                }
            }
        }
        TextButton(onClick = onSignOut) { Text("Sign Out") }
    }
}

// Display labels only; never change the stored workflow status.
private fun customerStatus(status: String): String = when (status.trim().lowercase(Locale.ROOT)) {
    "applied" -> "Application submitted"
    "closed" -> "Application closed"
    "loading..." -> "Loading application"
    "unknown", "" -> "Status unavailable"
    else -> status.replace('_', ' ').replaceFirstChar { it.uppercase() }
}

private fun formatEuro(amount: Double): String =
    NumberFormat.getCurrencyInstance(Locale("en", "IE")).format(amount)
