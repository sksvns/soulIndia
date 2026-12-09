import { BrowserRouter, Routes, Route } from 'react-router-dom'
import { ConfigProvider } from 'antd'
import { AuthProvider } from './auth/AuthContext'
import { ProtectedRoute } from './auth/ProtectedRoute'
import { AppLayout } from './layout/AppLayout'
import { LoginPage } from './pages/LoginPage'
import { DashboardPage } from './pages/DashboardPage'
import { PurchaseDashboardPage } from './pages/PurchaseDashboardPage'
import { SalesDashboardPage } from './pages/SalesDashboardPage'
import { TertiaryDashboardPage } from './pages/TertiaryDashboardPage'
import { L2LPage } from './pages/L2LPage'
import { OrdersVsDispatchPage } from './pages/OrdersVsDispatchPage'
import { ReturnsPage } from './pages/ReturnsPage'
import { StoresPage } from './pages/StoresPage'
import { CategoriesPage } from './pages/CategoriesPage'
import { SubcategoriesPage } from './pages/SubcategoriesPage'
import { ColorsPage } from './pages/ColorsPage'
import { SizesPage } from './pages/SizesPage'
import { FitsPage } from './pages/FitsPage'
import { TrendsPage } from './pages/TrendsPage'
import { UploadPage } from './pages/UploadPage'
import { SetupPage } from './pages/SetupPage'
import { DeleteDataPage } from './pages/DeleteDataPage'

function App() {
  return (
    <ConfigProvider theme={{ token: { colorPrimary: '#aa3bff' } }}>
      <BrowserRouter>
        <AuthProvider>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route element={<ProtectedRoute />}>
              <Route element={<AppLayout />}>
                <Route index element={<DashboardPage />} />
                <Route path="dashboard/purchase" element={<PurchaseDashboardPage />} />
                <Route path="dashboard/sales" element={<SalesDashboardPage />} />
                <Route path="dashboard/tertiary" element={<TertiaryDashboardPage />} />
                <Route path="l2l" element={<L2LPage />} />
                <Route path="orders-vs-dispatch" element={<OrdersVsDispatchPage />} />
                <Route path="returns" element={<ReturnsPage />} />
                <Route path="stores" element={<StoresPage />} />
                <Route path="categories" element={<CategoriesPage />} />
                <Route path="subcategories" element={<SubcategoriesPage />} />
                <Route path="colors" element={<ColorsPage />} />
                <Route path="sizes" element={<SizesPage />} />
                <Route path="fits" element={<FitsPage />} />
                <Route path="trends" element={<TrendsPage />} />
                <Route path="upload" element={<UploadPage />} />
                <Route path="gross-earning-rates" element={<SetupPage />} />
                <Route path="delete-data" element={<DeleteDataPage />} />
              </Route>
            </Route>
          </Routes>
        </AuthProvider>
      </BrowserRouter>
    </ConfigProvider>
  )
}

export default App
