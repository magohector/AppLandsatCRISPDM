# ===== Celda 0 =====
from google.colab import drive
drive.mount('/content/drive')

# ===== Celda 1 =====
!pip install pykrige
!pip install geopandas

# # Kernels

# ===== Celda 3 =====
'''
Universidad Internacional de la RIOJA
Autor: Héctor Andrés Mora Paz (2019) V.1.0
Autor: Héctor Andrés Mora Paz (2023) V.2.0
License: GPL
This file have at Belanche Kernel functions implementation and kernel propouse
'''
import numpy as np
import numpy.linalg as la
from sklearn.metrics.pairwise import manhattan_distances
from sklearn.metrics.pairwise import chi2_kernel,additive_chi2_kernel,laplacian_kernel,sigmoid_kernel,cosine_similarity
#Kernel functions definitions are at Belanche kernel Design paper
np.seterr(divide='ignore', invalid='ignore')

#POLYNOMIAL KERNEL m E N, a>0
def polynomial(x,y, degree=3, gamma=0.01,coef0=0.0):
    m=degree
    a=gamma
    return (a*np.dot(x,y)+1)**m
#RBF gamma>0, beta E (0,2]
def mrbf(x,y, degree=3, gamma=0.01,coef0=0.0):
    beta=degree
    sm=np.sum(gamma*(x-y)**beta)
    return np.exp(-sm)

#Hyperbolic tangent kernel a0>0, b<0
def hyperbolic(x,y, degree=3, gamma=0.01,coef0=0.0):
    b=coef0
    a=gamma
    return np.tanh(a*np.dot(x,y)+b)

#Triangle a>0
def triangle(x,y, degree=3, gamma=0.01,coef0=0.0):
    a=gamma
    norm=la.norm(np.subtract(x, y))
    if norm<=a:
        return 1-norm/a
    return 0

#ANOVA gamma>0, m E N
def radial_basic(x, y, degree=3, gamma=0.01,coef0=0.0):
    m=degree
    sm=0
    sm=np.sum(np.exp(-gamma*((x-y)**2)))
    return sm**m
#Rational quadratic a>0
def rquadratic(x,y, degree=3, gamma=0.01,coef0=0.1):
    a=coef0
    norm=la.norm(np.subtract(x, y))
    return 1-(norm**2)/(norm**2+a)
#Canberra gamma E (0,1]
def canberra(x,y, degree=3, gamma=0.01,coef0=0.0):
    sm=0
    d=x.shape[0]
    r=gamma*np.abs(x-y)/(np.abs(x)+np.abs(y))
    sm=np.sum(r[~np.isnan(r)])

    return 1-sm/d
#Truncated gamma>0
def truncated(x,y, degree=3, gamma=0.01,coef0=0.0):
    sm=0
    d=x.shape[0]
    val=1-np.abs(x-y)/gamma
    sm=np.sum(val[val>0])
    return sm/d
# Nuevas funciones kernel
# Additive Chi Squared Kernel
def chi_squared(x,y, degree=3, gamma=0.01,coef0=0.0):
    #print('x',x,'y',y)
    sm=0
    num=(x-y)**2
    den=x+y
    sm=np.sum(num/den)
    if np.isnan(sm) or np.isinf(sm):
      sm=0
    #print(sm)
    return -sm
# chi2_kernel

def chi2(x,y, degree=3, gamma=0.01,coef0=0.0):
    #print('x',x,'y',y)
    sm=0
    num=(x-y)**2
    den=x+y
    sm=np.sum(num/den)
    r=np.exp(-gamma*sm)
    print(r)
    if np.isnan(r) or np.isinf(r):
      print("yea")
      r=0

    return 0
# chi2_kernel
# laplacian kernel

def laplacian(x,y, degree=3, gamma=0.01,coef0=0.0):
    #print('x',x,'y',y)
    sm=np.abs(x-y).sum()
    r=np.exp(-gamma*sm)
    if np.isnan(r) or np.isinf(r):
      r=0
    return r
# sigmoid
def sigmoid(x,y, degree=3, gamma=0.01,coef0=0.0):
    #print('x',x,'y',y)
    sm=np.tanh(gamma*x@y+coef0)

    return sm
# cosine
def cosine(x,y, degree=3, gamma=0.01,coef0=0.0):
    #print('x',x,'y',y)
    sm=(x@y)/(np.linalg.norm(x)*np.linalg.norm(y))
    if np.isnan(sm) or np.isinf(sm):
      sm=0
    return sm
#Gram Matrix
def proxy_kernel(X, Y,K, degree=3, gamma=0.01,coef0=0.0):
    if K is None:
        K=mrbf

    gram_matrix = np.zeros((X.shape[0], Y.shape[0]))
    for i, x in enumerate(X):
        for j, y in enumerate(Y):
            gram_matrix[i, j] = K(x,y, degree, gamma,coef0)
    return gram_matrix
#POLYNOMIAL
#degree=3, gamma=0.01,coef0=0.0
#------------------------------------
#Gram matrix Kernel
#POLYNOMIAL
#degree=3, gamma=0.01,coef0=0.0
def polynomial_kernel(degree, gamma):
    def pk(X,Y):
        return proxy_kernel(X,Y,K=polynomial,degree=degree,gamma=gamma)
    return pk
#MRBF
def mrbf_kernel(degree=2, gamma=0.01):
    def mrbfk(X,Y):
        return proxy_kernel(X,Y,K=mrbf,degree=degree,gamma=gamma)
    return mrbfk
#HIPERBOLIC TAN
def hyperbolic_kernel(gamma,coef0):
    def hk(X,Y):
        return proxy_kernel(X,Y,K=hyperbolic,gamma=gamma,coef0=coef0)
    return hk
#TRIANGLE
def triangle_kernel(gamma):
    def tk(X,Y):
        return proxy_kernel(X,Y,K=triangle,gamma=gamma)
    return tk
#ANOVA
def radial_basic_kernel(degree, gamma):
    def rbk(X,Y):
        return proxy_kernel(X,Y,K=radial_basic,degree=degree,gamma=gamma)
    return rbk
#RATIONAL QUADRATIC
def rquadratic_kernel(degree, gamma,coef0):
    def rqk(X,Y):
        return proxy_kernel(X,Y,K=rquadratic,degree=degree,gamma=gamma,coef0=coef0)
    return rqk
#CANBERRA
def canberra_kernel(gamma):
    def ck(X,Y):
        return proxy_kernel(X,Y,K=canberra,gamma=gamma)
    return ck
#TRUNCATED
def truncated_kernel(gamma):
    def trk(X,Y):
        return proxy_kernel(X,Y,K=truncated,gamma=gamma)
    return trk
#chi_squared
def chi_squared_kernel2(gamma):
    def csq(X,Y):
        return proxy_kernel(X,Y,K=chi_squared,gamma=gamma)
    return csq
#chi2
def chi2_kernel2(gamma):
    def c2(X,Y):
        return proxy_kernel(X,Y,K=chi2,gamma=gamma)
    return c2
#LAPLACIAN
def laplacian_kernel2(gamma):
    def lpl(X,Y):
        return proxy_kernel(X,Y,K=laplacian,gamma=gamma)
    return lpl
#SIGMOID
def sigmoid_kernel2(gamma):
    def sigm(X,Y):
        return proxy_kernel(X,Y,K=sigmoid,gamma=gamma)
    return sigm
#Cos
def cosine_kernel2():
    def cos(X,Y):
        return proxy_kernel(X,Y,K=cosine)
    return cos

#---------------------------------------
#Callable Functions
def c_polynomial_kernel(degree, gamma):
    def pk(X,Y):
        return polynomial(X,Y, degree=degree, gamma=gamma)
    return pk
#MRBF
def c_mrbf_kernel(degree=2, gamma=0.01):
    def mrbfk(X,Y):
        return mrbf(X,Y,degree=degree,gamma=gamma)
    return mrbfk
#HIPERBOLIC TAN
def c_hyperbolic_kernel(gamma,coef0):
    def hk(X,Y):
        return hyperbolic(X,Y,gamma=0.01,coef0=0.0)
    return hk
#TRIANGLE
def c_triangle_kernel(gamma):
    def tk(X,Y):
        return triangle(X,Y,gamma=gamma)
    return tk
#ANOVA
def c_radial_basic_kernel(degree, gamma):
    def rbk(X,Y):
        return radial_basic(X,Y, degree=degree, gamma=gamma)
    return rbk
#RATIONAL QUADRATIC
def c_rquadratic_kernel(degree, gamma):
    def rqk(X,Y):
        return rquadratic(X,Y, degree=degree, gamma=gamma)
    return rqk
#CANBERRA
def c_canberra_kernel(gamma):
    def ck(X,Y):
        return canberra(X,Y,gamma=gamma)
    return ck
#TRUNCATED
def c_truncated_kernel(gamma):
    def trk(X,Y):
        return truncated(X,Y,gamma=gamma)
    return trk
#CHI SQUARED
def c_chi_squared_kernel(gamma):
    def csq(X,Y):
        return chi_squared(X,Y,gamma=gamma)
    return csq
#CHI2
def c_chi2_kernel(gamma):
    def c2(X,Y):
        return chi2(X,Y,gamma=gamma)
    return c2
#LAPLACIAN
def c_laplacian_kernel(gamma):
    def lpl(X,Y):
        return laplacian(X,Y,gamma=gamma)
    return lpl
#SIGMOID
def c_sigmoid_kernel(gamma):
    def sigm(X,Y):
        return sigmoid(X,Y,gamma=gamma)
    return sigm

#COSINE
def c_cosine_kernel():
    def cos(X,Y):
        return cosine(X,Y)
    return cos

# ===== Celda 4 =====
'''
Universidad Internacional de la RIOJA
Autor: Héctor Andrés Mora Paz (2019)
Autor: Héctor Andrés Mora Paz (2023) V.2.0
License: GPL
This file have the  Kernel Support Vector Machine (SVM)
to clasification and regresion implementation.
'''
#from .KernelUtilities import *
from sklearn.svm import SVC,SVR
from sklearn.model_selection import train_test_split
#Clasificator
class KSVC(SVC):

    def __init__(self, C=1.0, kernel='rbf', degree=2, gamma='auto',
                 coef0=0.0, shrinking=True, probability=False,
                 tol=1e-3, cache_size=200, class_weight=None,
                 verbose=False, max_iter=-1, decision_function_shape='ovr',
                 random_state=None,a=2):

        super().__init__(
        kernel=kernel, degree=degree, gamma=gamma,
        coef0=coef0, tol=tol, C=C, shrinking=shrinking,
        probability=probability, cache_size=cache_size,
        class_weight=class_weight, verbose=verbose, max_iter=max_iter,
        decision_function_shape=decision_function_shape,
        random_state=random_state)

        self.a=a

    def fit(self, X, y, sample_weight=None):

        if(self.kernel=="linear" or self.kernel== "poly" or self.kernel== "rbf"):
            super().fit(X,y)
            return self
        else:
            if(self.kernel=="mrbf"):
                self.kernel=mrbf_kernel(degree=self.degree, gamma=self.gamma)
                super().fit(X,y)
                return self
            if(self.kernel=="hyperbolic"):
                self.kernel=hyperbolic_kernel(self.gamma,self.coef0)
                super().fit(X,y)
                return self
            if(self.kernel=="triangle"):
                self.kernel=triangle_kernel(self.gamma)
                super().fit(X,y)
                return self
            if(self.kernel=="radial_basic"):
                self.kernel=radial_basic_kernel(self.degree, self.gamma)
                super().fit(X,y)
                return self
            if(self.kernel=="rquadratic"):
                self.kernel=rquadratic_kernel(self.degree, self.gamma, self.coef0)
                super().fit(X,y)
                return self
            if(self.kernel=="can"):
                self.kernel=canberra_kernel(self.gamma)
                super().fit(X,y)
                return self
            if(self.kernel=="tru"):
                self.kernel=truncated_kernel(self.gamma)
                super().fit(X,y)
                return self
            if(self.kernel=="chisq"):
                print("Chisq Ok")
                self.kernel=additive_chi2_kernel
                super().fit(X,y)
                return self
            if(self.kernel=="chi2"):
                self.kernel=chi2_kernel
                super().fit(X,y)
                return self
            if(self.kernel=="laplacian"):
                self.kernel=laplacian_kernel
                super().fit(X,y)
                return self
            if(self.kernel=="sigmoid"):
                self.kernel=sigmoid_kernel
                super().fit(X,y)
                return self
            if(self.kernel=="cosine"):
                self.kernel=cosine_similarity
                super().fit(X,y)
                return self


    def set_params(self, **parameters):
        for parameter, value in parameters.items():
            setattr(self, parameter, value)
        return self
#Regressor
class KSVR(SVR):

    def __init__(self, kernel='rbf', degree=2, gamma='scale',
                 coef0=0.0, tol=1e-3, C=1.0, epsilon=0.1, shrinking=True,
                 cache_size=200, verbose=False, max_iter=-1):

        super().__init__(
            kernel=kernel, degree=degree, gamma=gamma,
            coef0=coef0, tol=tol, C=C, epsilon=epsilon, verbose=verbose,
            shrinking=shrinking, cache_size=cache_size,
            max_iter=max_iter)

    def fit(self, X, y, sample_weight=None):

        if(self.kernel=="linear" or self.kernel== "poly" or self.kernel== "rbf"):
            super().fit(X,y)
            return self
        else:
            if(self.kernel=="mrbf"):
                self.kernel=mrbf_kernel(degree=self.degree, gamma=self.gamma)
                super().fit(X,y)
                return self
            if(self.kernel=="hyperbolic"):
                self.kernel=hyperbolic_kernel(self.gamma,self.coef0)
                super().fit(X,y)
                return self
            if(self.kernel=="triangle"):
                self.kernel=triangle_kernel(self.gamma)
                super().fit(X,y)
                return self
            if(self.kernel=="radial_basic"):
                self.kernel=radial_basic_kernel(self.degree, self.gamma)
                super().fit(X,y)
                return self
            if(self.kernel=="rquadratic"):
                self.kernel=rquadratic_kernel(self.degree, self.gamma, self.coef0)
                super().fit(X,y)
                return self
            if(self.kernel=="can"):
                self.kernel=canberra_kernel(self.gamma)
                super().fit(X,y)
                return self
            if(self.kernel=="tru"):
                self.kernel=truncated_kernel(self.gamma)
                super().fit(X,y)
                return self
            if(self.kernel=="chisq"):
                self.kernel=additive_chi2_kernel
                super().fit(X,y)
                return self
            if(self.kernel=="chi2"):
                self.kernel=chi2_kernel
                super().fit(X,y)
                return self
            if(self.kernel=="laplacian"):
                self.kernel=laplacian_kernel
                super().fit(X,y)
                return self
            if(self.kernel=="sigmoid"):
                self.kernel=sigmoid_kernel
                super().fit(X,y)
                return self
            if(self.kernel=="cosine"):
                self.kernel=cosine_similarity
                super().fit(X,y)
                return self

    def set_params(self, **parameters):
        for parameter, value in parameters.items():
            setattr(self, parameter, value)
        return self

# ===== Celda 5 =====
'''
Universidad Internacional de la RIOJA
Autor: Héctor Andrés Mora Paz (2019)
Autor: Héctor Andrés Mora Paz (2023) V.2.0
License: GPL
This file have the Kernel Artificial Neural
Network (ANN) to clasification and regresion implementation.
'''
from sklearn.neural_network import MLPClassifier,MLPRegressor
from sklearn.kernel_approximation import Nystroem
#Clasificator
class KANNC(MLPClassifier):

    def __init__(self, hidden_layer_sizes=(100,), activation="identity",
                 solver='adam', alpha=0.0001,
                 batch_size='auto', learning_rate="constant",
                 learning_rate_init=0.001, power_t=0.5, max_iter=200,
                 shuffle=True, random_state=None, tol=1e-4,
                 verbose=False, warm_start=False, momentum=0.9,
                 nesterovs_momentum=True, early_stopping=True,
                 validation_fraction=0.1, beta_1=0.9, beta_2=0.999,
                 epsilon=1e-8, n_iter_no_change=10, max_fun=15000,kernel='rbf', degree=2, gamma=0.1,
                     coef0=0.0):

        super().__init__(
            hidden_layer_sizes=hidden_layer_sizes,
            activation=activation, solver=solver, alpha=alpha,
            batch_size=batch_size, learning_rate=learning_rate,
            learning_rate_init=learning_rate_init, power_t=power_t,
            max_iter=max_iter, shuffle=shuffle,
            random_state=random_state, tol=tol, verbose=verbose,
            warm_start=warm_start, momentum=momentum,
            nesterovs_momentum=nesterovs_momentum,
            early_stopping=early_stopping,
            validation_fraction=validation_fraction,
            beta_1=beta_1, beta_2=beta_2, epsilon=epsilon,
            n_iter_no_change=n_iter_no_change)


        self.kernel=kernel
        self.gamma=gamma
        self.degree=degree
        self.coef0=coef0


    def fit(self, X, y):
        self.feature_map_nystroem=None
        self.isfit=False
        if(self.kernel=="linear"):
            super().fit(X,y)
            return self
        else:

            if(self.kernel=="poly"):
                self.feature_map_nystroem = Nystroem(kernel=c_polynomial_kernel(degree=self.degree, gamma=self.gamma))

            if(self.kernel=="rbf"):
                self.feature_map_nystroem = Nystroem(kernel=c_mrbf_kernel(degree=self.degree, gamma=self.gamma))
            if(self.kernel=="hyperbolic"):
                self.feature_map_nystroem = Nystroem(kernel=c_hyperbolic_kernel(gamma=self.gamma,coef0=self.coef0))
            if(self.kernel=="triangle"):
                self.feature_map_nystroem = Nystroem(kernel=c_triangle_kernel(gamma=self.gamma))
            if(self.kernel=="radial_basic"):
                self.feature_map_nystroem = Nystroem(kernel=c_radial_basic_kernel(degree=self.degree, gamma=self.gamma))
            if(self.kernel=="rquadratic"):
                self.feature_map_nystroem = Nystroem(kernel=c_rquadratic_kernel(degree=self.degree, gamma=self.gamma))
            if(self.kernel=="can"):
                self.feature_map_nystroem = Nystroem(kernel=c_canberra_kernel(gamma=self.gamma))
            if(self.kernel=="tru"):
                self.feature_map_nystroem = Nystroem(kernel=c_truncated_kernel(gamma=self.gamma))
            if(self.kernel=="chisq"):
                self.feature_map_nystroem = Nystroem(kernel=c_chi_squared_kernel(gamma=self.gamma))
            if(self.kernel=="chi2"):
                self.feature_map_nystroem = Nystroem(kernel=c_chi_squared_kernel(gamma=self.gamma))
            if(self.kernel=="laplacian"):
                self.feature_map_nystroem = Nystroem(kernel=c_laplacian_kernel(gamma=self.gamma))
            if(self.kernel=="sigmoid"):
                self.feature_map_nystroem = Nystroem(kernel=c_sigmoid_kernel(gamma=self.gamma))
            if(self.kernel=="cosine"):
                self.feature_map_nystroem = Nystroem(kernel=c_cosine_kernel())



            if not self.feature_map_nystroem is None:
                data_transformed = self.feature_map_nystroem.fit_transform(X)
                super().fit(data_transformed,y)
                self.isfit=True
                return self

    def set_params(self, **parameters):
        for parameter, value in parameters.items():
            setattr(self, parameter, value)
        return self
    def predict(self, X):
        if self.isfit:
            X=self.mtransform(X)
        return super().predict(X)
    def mtransform(self,X):
        if not self.feature_map_nystroem is None and self.isfit:
            return self.feature_map_nystroem.transform(X)
        return X

#Regresor
class KANNR(MLPRegressor):

    def __init__(self, hidden_layer_sizes=(100,), activation="identity",
                 solver='adam', alpha=0.0001,
                 batch_size='auto', learning_rate="constant",
                 learning_rate_init=0.001,
                 power_t=0.5, max_iter=200, shuffle=True,
                 random_state=None, tol=1e-4,
                 verbose=False, warm_start=False, momentum=0.9,
                 nesterovs_momentum=True, early_stopping=False,
                 validation_fraction=0.1, beta_1=0.9, beta_2=0.999,
                 epsilon=1e-8, n_iter_no_change=10, max_fun=15000,kernel='rbf', degree=2, gamma=0.1,
                     coef0=0.0):
        super().__init__(
            hidden_layer_sizes=hidden_layer_sizes,
            activation=activation, solver=solver, alpha=alpha,
            batch_size=batch_size, learning_rate=learning_rate,
            learning_rate_init=learning_rate_init, power_t=power_t,
            max_iter=max_iter, shuffle=shuffle,
            random_state=random_state, tol=tol, verbose=verbose,
            warm_start=warm_start, momentum=momentum,
            nesterovs_momentum=nesterovs_momentum,
            early_stopping=early_stopping,
            validation_fraction=validation_fraction,
            beta_1=beta_1, beta_2=beta_2, epsilon=epsilon,
            n_iter_no_change=n_iter_no_change)


        self.kernel=kernel
        self.gamma=gamma
        self.degree=degree
        self.coef0=coef0


    def fit(self, X, y):
        self.feature_map_nystroem=None
        self.isfit=False
        if(self.kernel=="linear"):
            super().fit(X,y)
            return self
        else:

            if(self.kernel=="poly"):
                self.feature_map_nystroem = Nystroem(kernel=c_polynomial_kernel(degree=self.degree, gamma=self.gamma))

            if(self.kernel=="rbf"):
                self.feature_map_nystroem = Nystroem(kernel=c_mrbf_kernel(degree=self.degree, gamma=self.gamma))
            if(self.kernel=="hyperbolic"):
                self.feature_map_nystroem = Nystroem(kernel=c_hyperbolic_kernel(gamma=self.gamma,coef0=self.coef0))
            if(self.kernel=="triangle"):
                self.feature_map_nystroem = Nystroem(kernel=c_triangle_kernel(gamma=self.gamma))
            if(self.kernel=="radial_basic"):
                self.feature_map_nystroem = Nystroem(kernel=c_radial_basic_kernel(degree=self.degree, gamma=self.gamma))
            if(self.kernel=="rquadratic"):
                self.feature_map_nystroem = Nystroem(kernel=c_rquadratic_kernel(degree=self.degree, gamma=self.gamma))
            if(self.kernel=="can"):
                self.feature_map_nystroem = Nystroem(kernel=c_canberra_kernel(gamma=self.gamma))
            if(self.kernel=="tru"):
                self.feature_map_nystroem = Nystroem(kernel=c_truncated_kernel(gamma=self.gamma))
            if(self.kernel=="chisq"):
                self.feature_map_nystroem = Nystroem(kernel=c_chi_squared_kernel(gamma=self.gamma))
            if(self.kernel=="chi2"):
                self.feature_map_nystroem = Nystroem(kernel=c_chi_squared_kernel(gamma=self.gamma))
            if(self.kernel=="laplacian"):
                self.feature_map_nystroem = Nystroem(kernel=c_laplacian_kernel(gamma=self.gamma))
            if(self.kernel=="sigmoid"):
                self.feature_map_nystroem = Nystroem(kernel=c_sigmoid_kernel(gamma=self.gamma))
            if(self.kernel=="cosine"):
                self.feature_map_nystroem = Nystroem(kernel=c_cosine_kernel())



            if not self.feature_map_nystroem is None:
                data_transformed = self.feature_map_nystroem.fit_transform(X)
                super().fit(data_transformed,y)
                self.isfit=True
                return self

    def set_params(self, **parameters):
        for parameter, value in parameters.items():
            setattr(self, parameter, value)
        return self
    def predict(self, X):
        if self.isfit:
            X=self.mtransform(X)
        return super().predict(X)
    def mtransform(self,X):
        if not self.feature_map_nystroem is None and self.isfit:
            X=self.feature_map_nystroem.transform(X)
            return X
        return X

# # Experimental Setup

# ===== Celda 7 =====
import pykrige #biblioteca de geoestadística
import pykrige.kriging_tools as kt #herramientas para exportar e importar archivos .asc con biblioteca PyKrige
from pykrige.ok import OrdinaryKriging #Kriging Ordinario con PyKrige
import pandas as pd #biblioteca de manipulación y análisis de datos
import numpy as np #biblioteca de funciones matemáticas
import matplotlib.pyplot as plt #biblioteca de generación de gráficos

import geopandas as gpd
import matplotlib.style
import matplotlib as mpl
from shapely.geometry import MultiPoint

# ===== Celda 8 =====
path0="/content/drive/MyDrive/Clase espejo/ClaseEspejo/Datasets/"
path="/content/drive/MyDrive/Clase espejo/ClaseEspejo/narino/"
#mpl.style.use('seaborn-whitegrid')
shapefile = gpd.read_file(path+"narino_3857.shp")
print(shapefile['geometry'])

# ===== Celda 9 =====
shapefile.plot()

# ===== Celda 10 =====
from shapely.geometry import MultiPolygon, Polygon

def points_from_polygons(polygons):
    points = []
    for geom in polygons:
        if isinstance(geom, MultiPolygon):
            polys = list(geom.geoms) # Iterate over the individual polygons within the MultiPolygon
        elif isinstance(geom, Polygon):
            polys = [geom]
        else:
            continue # Skip if not a Polygon or MultiPolygon

        for polygon in polys:
            for point in polygon.exterior.coords:
                points.append(point)

            for interior in polygon.interiors:
                for point in interior.coords:
                    points.append(point)

    return points

# ===== Celda 11 =====
points = points_from_polygons([shapefile['geometry'].iloc[0]])
#points = path_from_polygons(shapefile['geometry'])

#x = [point[0] for point in points]
#y = [point[1] for point in points]

# ===== Celda 12 =====
shp=shapefile['geometry']

# ===== Celda 13 =====
import pandas as pd

from sklearn.model_selection import  GridSearchCV, RandomizedSearchCV
#from sklearnkernels.KSVM import  KSVC,KSVR

from sklearn.model_selection import train_test_split,KFold, cross_val_score,ShuffleSplit
from sklearn.preprocessing import MinMaxScaler
from sklearn.preprocessing import Normalizer
from sklearn.preprocessing import StandardScaler,FunctionTransformer
import numpy as np
from time import time
from multiprocessing.pool import Pool
from sklearn.metrics import mean_absolute_error,mean_squared_error,median_absolute_error
import matplotlib.pyplot as plt
import matplotlib.tri as tri
import numpy as np
from sklearn.gaussian_process import GaussianProcessRegressor
from matplotlib.colors import LinearSegmentedColormap

# ===== Celda 14 =====
dff=pd.read_csv(path0+'landsat_model.csv')
dff

# ===== Celda 15 =====
list(zip(dff.min(),dff.max()))

# ===== Celda 16 =====
dff["value"].hist()

# ===== Celda 17 =====
def targeter(n_clases,min_v,max_v, val):
  intervals=np.linspace(min_v,max_v,n_clases+1)

  n=len(intervals)
  for i in range(n-1):
    if val>=intervals[i] and val<intervals[i+1]:
      return i;
    if val == max_v:
      return n_clases-1


# ===== Celda 18 =====
print(dff['value'][(dff['value']>=188.5)& (dff['value']<203.2)].shape)
print(dff['value'][(dff['value']>=203.2)& (dff['value']<217.9)].shape)
print(dff['value'][(dff['value']>=217.9)& (dff['value']<232.6)].shape)
print(dff['value'][(dff['value']>=232.6)& (dff['value']<247.3)].shape)

# ===== Celda 19 =====
min_v=dff.value.min()
max_v=dff.value.max()
min_v,max_v

# ===== Celda 20 =====
from sklearn.preprocessing import KBinsDiscretizer

n_clases=4
dff['class_eq']=dff.value.apply(lambda x: targeter(n_clases,min_v,max_v,x))

dff['class2_km']=KBinsDiscretizer(n_bins=n_clases, encode='ordinal',strategy = "kmeans").fit_transform(dff[['value']])

dff['class2_qt']=KBinsDiscretizer(n_bins=n_clases, encode='ordinal',strategy = "quantile").fit_transform(dff[['value']])

dff['class2_uf']=KBinsDiscretizer(n_bins=n_clases, encode='ordinal',strategy = "uniform").fit_transform(dff[['value']])

# ===== Celda 21 =====

dff

# ===== Celda 22 =====
plt.figure(figsize=(6,6))
plt.subplot(2,2,1)
plt.title("Equal ranges")
dff["class_eq"].hist()
plt.subplot(2,2,2)
dff["class2_km"].hist()
plt.title("K-means")
plt.subplot(2,2,3)
dff["class2_qt"].hist()
plt.title("Quantil")
plt.subplot(2,2,4)
dff["class2_uf"].hist()
plt.title("Uniform")

# ===== Celda 23 =====
np.unique(dff['class_eq']),np.unique(dff['class2_km']),np.unique(dff['class2_qt']),np.unique(dff['class2_uf'])

# ===== Celda 24 =====
dff.drop(['value'], axis=1, inplace=True)
dff

# # Experimentación
# 
# Se extraen las carácteristicas y etiquetas del conjunto de datos

# ===== Celda 26 =====
dff.iloc[:,0:9]

# ===== Celda 27 =====
dff.iloc[:,-4],dff.iloc[:,-3],dff.iloc[:,-2],dff.iloc[:,-1]

# ===== Celda 28 =====

X=dff.iloc[:,0:9].to_numpy()
yeq=dff.iloc[:,-4].to_numpy()
ykm=dff.iloc[:,-3].to_numpy()
yqt=dff.iloc[:,-2].to_numpy()
yuf=dff.iloc[:,-1].to_numpy()
X.shape,yeq.shape

# ### Partición de datos

# ### PipeLines

# ===== Celda 31 =====
from sklearn.pipeline import Pipeline

# ===== Celda 32 =====
def clip_to_zero(X):
    # a_min=0.0 asegura que el valor mínimo sea 0.
    # a_max=None significa que no hay límite superior.
    return np.clip(X, a_min=0.0, a_max=None)
clip_transformer = FunctionTransformer(clip_to_zero, validate=True)

# ===== Celda 33 =====
from sklearn.svm import  SVC
p_sts_ksvc = Pipeline([('sscaler', StandardScaler()), ('svc', KSVC())])
p_mms_ksvc = Pipeline([('mscaler', MinMaxScaler()), ('svc', KSVC())])
p_nms_ksvc = Pipeline([('nscaler', Normalizer()), ('svc', KSVC())])

p_sts_c_ksvc = Pipeline([('sscaler', StandardScaler()),('clip',clip_transformer), ('svc', KSVC())])
p_mms_c_ksvc = Pipeline([('mscaler', MinMaxScaler()),('clip',clip_transformer) ,('svc', KSVC())])
p_nms_c_ksvc = Pipeline([('nscaler', Normalizer()), ('clip',clip_transformer),('svc', KSVC())])



pipes=[{"name":"SScaler","pipe":p_sts_ksvc},{"name":"MMScaler","pipe":p_mms_ksvc},{"name":"NMScaler","pipe":p_nms_ksvc}]

pipes_c=[{"name":"SScaler","pipe":p_sts_c_ksvc},{"name":"MMScaler","pipe":p_mms_c_ksvc},{"name":"NMScaler","pipe":p_nms_c_ksvc}]

# ### Parametros

# ===== Celda 35 =====
rq_params={"svc__kernel": ['rquadratic'], "svc__C": np.logspace(0,5,10),"svc__coef0" : np.logspace(-4,4,20),"svc__gamma" : ["auto"]}
rbf_params={"svc__kernel": ['rbf'],"svc__C": np.logspace(0,5,10), "svc__gamma" : np.logspace(-4,4,20)}
tru_params={"svc__kernel": ['tru'],"svc__C": np.logspace(0,5,10), "svc__gamma" : np.logspace(-4,4,20)}
can_params={"svc__kernel": ['can'],"svc__C": np.logspace(0,5,10),"svc__gamma" : np.logspace(-4,4,20)}
rb_params={"svc__kernel": ['radial_basic'],"svc__C": np.logspace(0,5,10),"svc__gamma" : np.logspace(-4,4,20)}
tri_params={"svc__kernel": ['triangle'],"svc__C": np.logspace(0,5,10),"svc__gamma" : np.logspace(-4,4,20)}
hp_params={"svc__kernel": ['hyperbolic'],"svc__C": np.logspace(0,5,10), "svc__gamma" : np.logspace(-4,4,20)}
chq_params={"svc__kernel": ['chisq'],"svc__C": np.logspace(0,5,10)}
ch2_params={"svc__kernel": ['chi2'],"svc__C": np.logspace(0,5,10), "svc__gamma" : np.logspace(-4,4,20)}
lap_params={"svc__kernel": ['laplacian'],"svc__C": np.logspace(0,5,10), "svc__gamma" : np.logspace(-4,4,20)}
sig_params={"svc__kernel": ['sigmoid'],"svc__C": np.logspace(0,5,10), "svc__gamma" : np.logspace(-4,4,20)}
cos_params={"svc__kernel": ['cosine'],"svc__C": np.logspace(0,5,10)}
params=[chq_params,ch2_params,lap_params,sig_params,cos_params,rq_params,rbf_params,tru_params,can_params,rb_params,tri_params,hp_params]
#params=[rbf_params]

# ## Sintonizando

# ===== Celda 37 =====
X_train,X_test,y_train,y_test=train_test_split(X,yeq,test_size=0.2,random_state=2021)

# ===== Celda 38 =====
p_sts_ksvc = Pipeline([('sscaler', StandardScaler()), ('clip',clip_transformer),('svc', KANNC(kernel="chi2",gamma=0.1))])
p_sts_ksvc.fit(X_train,y_train)

# ===== Celda 39 =====
p_sts_ksvc.score(X_test,y_test)

# ===== Celda 40 =====
def random_searchFit(X_train,X_test,y_train,y_test,filename):
  best_params=[]
  for index,pipe in enumerate(pipes):
    print(pipe["name"])
    for param in params:
      print(param)
      if param['svc__kernel'][0]=='chisq' or param['svc__kernel'][0]=='chi2':
        pipe=pipes_c[index]

      clf=RandomizedSearchCV(pipe["pipe"],param,cv=5, random_state=2025, n_jobs=-1)
      clf.fit(X_train,y_train)
      print("best tuning score",clf.best_score_)
      bes_model=clf.best_estimator_.fit(X_train,y_train)
      score=bes_model.score(X_test,y_test)
      print("best model score",score)
      print("best params",clf.best_params_)

      best_params.append({"pipe":pipe["name"],"best_params":clf.best_params_,"hpscore":clf.best_score_,"score":score, "cv_results":clf.cv_results_})


  lst_best_params=[]

  for bp in  best_params:
    mean_test_score=bp['cv_results']['mean_test_score']
    mean_fit_time=bp['cv_results']['mean_fit_time']
    mean_score_time=bp['cv_results']['mean_score_time']
    std_test_score=bp['cv_results']['std_test_score']
    std_fit_time=bp['cv_results']['std_fit_time']
    std_score_time=bp['cv_results']['std_score_time']


    i=np.argmax(mean_test_score)
    lst_best_params.append({
        'Scaler':bp['pipe'],
        'kernel':bp['best_params']['svc__kernel'],
        'mean_test_score':mean_test_score[i],
        'std_test_score':std_test_score[i],
        'mean_fit_time':mean_fit_time[i],
        'std_fit_time':std_fit_time[i],
        'mean_score_time':mean_score_time[i],
        'std_score_time':std_score_time[i],
        'best_param':bp['best_params'],
        'hpscore':bp['hpscore'],
        'score':bp['score']
        })
  df_bp=pd.DataFrame(lst_best_params)
  display(df_bp)
  df_bp.to_csv(path0+filename)

# ===== Celda 41 =====
ys=[yeq,ykm,yqt,yuf]
files=["equal.csv","kmean.csv","quatil.csv","uniform.csv"]
for i,y in enumerate(ys):
  print(files[i])
  X_train,X_test,y_train,y_test=train_test_split(X,y,test_size=0.2,random_state=2025)
  random_searchFit(X_train,X_test,y_train,y_test,files[i])

# ===== Celda 42 =====
np.unique(yeq)

# ===== Celda 43 =====
yeq[yeq==3]

# # Recovery results

# ===== Celda 45 =====
import pandas as pd

files=["equal.csv","kmean.csv","quatil.csv","uniform.csv"]
for file in files:
  df=pd.read_csv(path0+file)
  print(file)
  display(df)
  print("Algoritmos con R^2>0.9")
  display(df[df['score']>0.9])


# # R^2 mayor a 0.9

# ===== Celda 47 =====
for file in files:
  df=pd.read_csv(path0+file)
  print(file)
  print("Algoritmos con R^2>0.9")
  display(df[df['score']>0.9])
  best_param=df_results[df_results['score']>0.9].iloc[-1:,:]['best_param']